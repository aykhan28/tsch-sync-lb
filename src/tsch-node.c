/*
 * tsch-sync-lb: sensor firmware.
 *
 * - Joins its home network (odd IDs -> R1, even IDs -> R2) via the run-time
 *   PAN filter in sync-lb-common.c.
 * - Sends one UDP packet to the current DODAG root every SYNC_LB_R1_PERIOD_S
 *   or SYNC_LB_R2_PERIOD_S seconds (by home network; the rate is an
 *   application property and does not change after a handoff). With
 *   SYNC_LB_REVERSE_TIME_S > 0 the two periods are swapped at that time.
 * - A packet is sent only when the node has an upward route (TSCH associated
 *   to the expected PAN and an RPL preferred parent); otherwise it is counted
 *   as an application drop (q_drop) and lost.
 *
 * SYNC_LB_MODE 0 (baseline, break-before-make): node SYNC_LB_HANDOFF_NODE
 *   leaves its TSCH network and RPL DODAG at SYNC_LB_HANDOFF_TIME_S, scans
 *   for an EB of the other PAN, resynchronizes and rejoins RPL. Any other node
 *   that loses its network follows its previous time source (subtree follow).
 *
 * SYNC_LB_MODE 1 (synchronized, make-before-break): the SDN controller sends
 *   LINK commands (pre-reserved dedicated cells) and a SWITCH command with a
 *   target ASN. At that ASN the node changes PAN, moves its time source to the
 *   new parent (both networks share ASN and slot boundaries, so no scanning
 *   and no resynchronization are needed), replaces its RPL DODAG and solicits
 *   a DIO from the new parent with unicast DIS over the reserved cells.
 *
 * t_ms is the mote-local clock (ms since mote boot); analysis uses the Cooja
 * log timestamp (global simulation time) instead.
 *
 * Log lines (one event per line, key=value):
 *   BOOT node=<id> home=<net> rate_s=<s> t_ms=<ms>
 *   DATA_TX node=<id> seq=<n> net=<net> t_ms=<ms> sent=<0|1>
 *   TELEM node=<id> net=<net> parent=<id> q_occ=<n> q_drop=<n> rate_s=<s>
 *         cell_util=<%> dc_tx=<%> dc_rx=<%> asn=<asn> t_ms=<ms> rej_eb=<n>
 *   TSCH_JOINED node=<id> net=<net> pan=<hex> ts=<id> t_ms=<ms> asn=<asn>
 *   TSCH_LEFT node=<id> net=<net> t_ms=<ms> follow=<id|0>
 *   PRE_RESERVE node=<id> opt=<1 TX|2 RX> peer=<id> ts=<n> ch=<n> asn=<asn> ok=<0|1>
 *   SWITCH_SCHEDULED node=<id> to=R<net> parent=<id> target_asn=<asn> asn=<asn>
 *   HANDOFF_START node=<id> from=R<net> to=R<net> t_ms=<ms> asn=<asn> mode=<bbm|mbb>
 *   HANDOFF_DONE node=<id> net=<net> t_ms=<ms> asn=<asn> join_ms=<ms>
 *   SUBTREE_SWITCH node=<id> from=R<net> to=R<net> t_ms=<ms> asn=<asn>
 *   REJOIN_DONE node=<id> net=<net> t_ms=<ms> asn=<asn> outage_ms=<ms>
 *   RATE_CHANGE node=<id> rate_s=<s> t_ms=<ms>
 */
#include "contiki.h"
#include "sys/node-id.h"
#include "sys/energest.h"
#include "lib/random.h"
#include "net/routing/routing.h"
#include "net/routing/rpl-lite/rpl.h"
#include "net/routing/rpl-lite/rpl-icmp6.h"
#include "net/netstack.h"
#include "net/link-stats.h"
#include "net/ipv6/simple-udp.h"
#include "net/mac/tsch/tsch.h"
#include "net/mac/framer/frame802154.h"
#include "sync-lb-common.h"

#include <stdio.h>
#include <string.h>

PROCESS(sync_lb_node_process, "tsch-sync-lb node");
AUTOSTART_PROCESSES(&sync_lb_node_process);

static struct simple_udp_connection udp_conn;
static struct simple_udp_connection telem_conn;
static struct simple_udp_connection ctrl_conn;
static uint8_t home_net;
static uint8_t cur_net;
static uint16_t period_s;
static uint32_t seq;
static uint32_t q_drop;

static linkaddr_t last_ts;
static uint8_t last_ts_valid;
static uint8_t ever_joined;

/* Handoff / rejoin bookkeeping */
static uint8_t handoff_active;
static unsigned long handoff_start_ms;
static uint8_t rejoin_pending;
static unsigned long left_ms;

/* Pending make-before-break switch */
static uint8_t sw_pending;
static uint8_t sw_net;
static uint16_t sw_parent;
static uint32_t sw_target_asn;
static uint16_t dis_target;
static uint8_t dis_tries;

/* Dedicated TX cells installed per peer (for cell utilization) */
#define MAX_DEDICATED 8
static struct { uint16_t peer, ts, ch; uint8_t opt; } dedicated[MAX_DEDICATED];

/* Energest / link-stats snapshots */
static uint64_t last_tx, last_rx, last_total;
static uint16_t util_parent;
static uint32_t util_last_tx;
static clock_time_t util_last_time;

static struct etimer poll_timer;
static struct etimer switch_timer;
static struct etimer dis_timer;
static struct etimer send_timer;

/*---------------------------------------------------------------------------*/
static uint16_t
parent_id(void)
{
  if(curr_instance.used && curr_instance.dag.preferred_parent != NULL) {
    return sync_lb_id_of_lladdr(rpl_neighbor_get_lladdr(curr_instance.dag.preferred_parent));
  }
  return 0;
}
/*---------------------------------------------------------------------------*/
static int
can_send(void)
{
  return tsch_is_associated
         && frame802154_get_pan_id() == sync_lb_target_pan
         && NETSTACK_ROUTING.node_has_joined()
         && parent_id() != 0;
}
/*---------------------------------------------------------------------------*/
static unsigned
pct_bp(uint64_t part, uint64_t total)
{
  return total ? (unsigned)(part * 10000 / total) : 0;
}
/*---------------------------------------------------------------------------*/
static unsigned
dedicated_tx_cells_to(uint16_t peer)
{
  unsigned i, n = 0;
  for(i = 0; i < MAX_DEDICATED; i++) {
    if(dedicated[i].peer == peer && (dedicated[i].opt & 1)) {
      n++;
    }
  }
  return n;
}
/*---------------------------------------------------------------------------*/
/* MAC transmission attempts towards the parent divided by the number of
 * TX-capable cells (shared + dedicated) towards it in the same interval */
static unsigned
cell_util_bp(void)
{
  uint16_t p = parent_id();
  linkaddr_t addr;
  const struct link_stats *ls;
  uint32_t tx = 0;
  clock_time_t now = clock_time();
  uint64_t opportunities;
  unsigned bp = 0;

  if(p != 0) {
    sync_lb_lladdr_of_id(p, &addr);
    ls = link_stats_from_lladdr(&addr);
    if(ls != NULL) {
      tx = ls->cnt_total.num_packets_tx + ls->cnt_current.num_packets_tx;
    }
  }
  if(p == util_parent && tx >= util_last_tx && now > util_last_time) {
    opportunities = (uint64_t)(now - util_last_time) * 1000 / CLOCK_SECOND
                    / (SYNC_LB_SLOTFRAME_LEN * 10) * (1 + dedicated_tx_cells_to(p));
    bp = opportunities ? (unsigned)((uint64_t)(tx - util_last_tx) * 10000 / opportunities) : 0;
  }
  util_parent = p;
  util_last_tx = tx;
  util_last_time = now;
  return bp;
}
/*---------------------------------------------------------------------------*/
static void
telemetry(void)
{
  uint64_t tx, rx, total;
  unsigned dc_tx, dc_rx, util;
  struct sync_lb_telem t;
  uip_ipaddr_t dest;

  energest_flush();
  tx = energest_type_time(ENERGEST_TYPE_TRANSMIT);
  rx = energest_type_time(ENERGEST_TYPE_LISTEN);
  total = ENERGEST_GET_TOTAL_TIME();
  dc_tx = pct_bp(tx - last_tx, total - last_total);
  dc_rx = pct_bp(rx - last_rx, total - last_total);
  util = cell_util_bp();
  last_tx = tx;
  last_rx = rx;
  last_total = total;

  printf("TELEM node=%u net=%u parent=%u q_occ=%d q_drop=%lu rate_s=%u"
         " cell_util=%u.%02u dc_tx=%u.%02u dc_rx=%u.%02u asn=%llu t_ms=%lu rej_eb=%lu\n",
         node_id, cur_net, parent_id(), tsch_queue_global_packet_count(),
         (unsigned long)q_drop, period_s, util / 100, util % 100,
         dc_tx / 100, dc_tx % 100, dc_rx / 100, dc_rx % 100,
         sync_lb_asn(), sync_lb_now_ms(), (unsigned long)sync_lb_rejected_ebs);

#if SYNC_LB_MODE == 1
  /* In-band report to the SDN controller (via the current root) */
  if(can_send() && NETSTACK_ROUTING.get_root_ipaddr(&dest)) {
    t.node = node_id;
    t.net = cur_net;
    t.parent = parent_id();
    t.rate_s = period_s;
    t.q_occ = tsch_queue_global_packet_count();
    t.q_drop = q_drop;
    t.cell_util_bp = util;
    t.dc_bp = dc_tx + dc_rx;
    simple_udp_sendto(&telem_conn, &t, sizeof(t), &dest);
  }
#else
  (void)t;
  (void)dest;
#endif
}
/*---------------------------------------------------------------------------*/
static void
send_data(void)
{
  struct sync_lb_payload p;
  uip_ipaddr_t dest;
  int sent = 0;

  seq++;
  if(can_send() && NETSTACK_ROUTING.get_root_ipaddr(&dest)) {
    p.src = node_id;
    p.seq = seq;
    p.tx_ms = sync_lb_now_ms();
    simple_udp_sendto(&udp_conn, &p, sizeof(p), &dest);
    sent = 1;
  } else {
    q_drop++;
  }
  printf("DATA_TX node=%u seq=%lu net=%u t_ms=%lu sent=%d\n",
         node_id, (unsigned long)seq, cur_net, sync_lb_now_ms(), sent);
}
/*---------------------------------------------------------------------------*/
static void
send_dis_to(uint16_t id)
{
  uip_ipaddr_t addr;
  sync_lb_ipaddr_of_id(id, 0xfe80, &addr);
  rpl_icmp6_dis_output(&addr);
}
/*---------------------------------------------------------------------------*/
static void
ack_ctrl(const struct sync_lb_ctrl *m)
{
  struct sync_lb_ctrl a;
  uip_ipaddr_t dest;

  if(!NETSTACK_ROUTING.get_root_ipaddr(&dest)) {
    return;
  }
  a = *m;
  a.a2 = m->type;
  a.type = SYNC_LB_CTRL_ACK;
  a.node = node_id;
  simple_udp_sendto(&ctrl_conn, &a, sizeof(a), &dest);
}
/*---------------------------------------------------------------------------*/
static void
arm_switch_timer(void)
{
  unsigned long long now = sync_lb_asn();
  unsigned long slots = sw_target_asn > now ? (unsigned long)(sw_target_asn - now) : 0;
  etimer_set(&switch_timer, slots == 0 ? 1 : slots * 10 * CLOCK_SECOND / 1000);
}
/*---------------------------------------------------------------------------*/
static void
ctrl_rx_callback(struct simple_udp_connection *c,
                 const uip_ipaddr_t *sender_addr, uint16_t sender_port,
                 const uip_ipaddr_t *receiver_addr, uint16_t receiver_port,
                 const uint8_t *data, uint16_t datalen)
{
  struct sync_lb_ctrl m;
  int ok, i;

  if(datalen != sizeof(m)) {
    return;
  }
  memcpy(&m, data, sizeof(m));
  if(m.node != node_id) {
    return;
  }
  switch(m.type) {
  case SYNC_LB_CTRL_LINK:
    /* Idempotent: a retransmitted LINK replaces the same cell */
    ok = sync_lb_add_dedicated_link(m.a, m.b, m.c, m.d);
    if(ok) {
      for(i = 0; i < MAX_DEDICATED; i++) {
        if(dedicated[i].peer != 0 && dedicated[i].ts == m.c && dedicated[i].ch == m.d) {
          dedicated[i].peer = 0;
        }
      }
      for(i = 0; i < MAX_DEDICATED; i++) {
        if(dedicated[i].peer == 0) {
          dedicated[i].peer = m.b;
          dedicated[i].ts = m.c;
          dedicated[i].ch = m.d;
          dedicated[i].opt = m.a;
          break;
        }
      }
    }
    printf("PRE_RESERVE node=%u opt=%u peer=%u ts=%u ch=%u asn=%llu ok=%d\n",
           node_id, m.a, m.b, m.c, m.d, sync_lb_asn(), ok);
    break;
  case SYNC_LB_CTRL_UNLINK:
    ok = sync_lb_remove_dedicated_link(m.c, m.d);
    for(i = 0; i < MAX_DEDICATED; i++) {
      if(dedicated[i].ts == m.c && dedicated[i].ch == m.d) {
        dedicated[i].peer = 0;
      }
    }
    printf("UNLINK node=%u ts=%u ch=%u ok=%d\n", node_id, m.c, m.d, ok);
    break;
  case SYNC_LB_CTRL_SWITCH:
    if(sw_pending || (cur_net == m.a && parent_id() == m.b)) {
      break;      /* retransmission of a pending or completed switch */
    }
    sw_pending = 1;
    sw_net = m.a;
    sw_parent = m.b;
    sw_target_asn = m.asn;
    printf("SWITCH_SCHEDULED node=%u to=R%u parent=%u target_asn=%lu asn=%llu\n",
           node_id, sw_net, sw_parent, (unsigned long)sw_target_asn, sync_lb_asn());
    PROCESS_CONTEXT_BEGIN(&sync_lb_node_process);
    arm_switch_timer();
    PROCESS_CONTEXT_END(&sync_lb_node_process);
    break;
  default:
    return;
  }
  ack_ctrl(&m);
}
/*---------------------------------------------------------------------------*/
/* Make-before-break switch, executed at the target ASN */
static void
do_switch(void)
{
  linkaddr_t p;
  uint8_t from = cur_net;
  uint8_t lead = parent_id() != sw_parent;

  sw_pending = 0;
  if(lead) {
    printf("HANDOFF_START node=%u from=R%u to=R%u t_ms=%lu asn=%llu mode=mbb target_asn=%lu\n",
           node_id, from, sw_net, sync_lb_now_ms(), sync_lb_asn(), (unsigned long)sw_target_asn);
    handoff_active = 1;
    handoff_start_ms = sync_lb_now_ms();
  } else {
    printf("SUBTREE_SWITCH node=%u from=R%u to=R%u t_ms=%lu asn=%llu target_asn=%lu\n",
           node_id, from, sw_net, sync_lb_now_ms(), sync_lb_asn(), (unsigned long)sw_target_asn);
    rejoin_pending = 1;
    left_ms = sync_lb_now_ms();
  }

  /* MAC: same ASN and slot boundaries in both networks -> just change PAN,
   * shared cell partition and time source. No scan, no resynchronization. */
  sync_lb_target_pan = sync_lb_pan_of_net(sw_net);
  frame802154_set_pan_id(sync_lb_target_pan);
  sync_lb_apply_shared_cell(sw_net);
  cur_net = sw_net;
  sync_lb_lladdr_of_id(sw_parent, &p);
  tsch_queue_add_nbr(&p);
  tsch_queue_update_time_source(&p);

  /* Routing: replace the DODAG and solicit a DIO from the new parent */
  rpl_dag_leave();
  dis_target = sw_parent;
  dis_tries = 1;
  send_dis_to(dis_target);
  etimer_set(&dis_timer, SYNC_LB_DIS_RETRY_MS * CLOCK_SECOND / 1000);
  etimer_set(&poll_timer, CLOCK_SECOND / 100);
}
/*---------------------------------------------------------------------------*/
static void
handle_tsch_events(void)
{
  uint8_t ev = sync_lb_events;
  sync_lb_events = 0;

  /* tsch_init() also runs the leaving callback; ignore it before first join */
  if((ev & SYNC_LB_EV_LEFT) && ever_joined) {
    left_ms = sync_lb_now_ms();
    if(!handoff_active && last_ts_valid) {
      /* Orphaned: follow the previous time source to whatever PAN it is in */
      linkaddr_copy(&sync_lb_follow_addr, &last_ts);
      sync_lb_follow_valid = 1;
      rejoin_pending = 1;
    }
    last_ts_valid = 0;
    printf("TSCH_LEFT node=%u net=%u t_ms=%lu follow=%u\n", node_id, cur_net,
           left_ms, sync_lb_follow_valid ? sync_lb_id_of_lladdr(&sync_lb_follow_addr) : 0);
    /* Clean RPL leave. NETSTACK_ROUTING.leave_network() maps to
     * rpl_dag_poison_and_leave() in RPL-lite, which keeps the old DODAG for
     * RPL_DELAY_BEFORE_LEAVING (5 min) and meanwhile ignores DIOs of any
     * other DODAG. The node is already off the old TSCH network, so nobody
     * can hear the poisoning: leave immediately instead. */
    rpl_dag_leave();
    etimer_set(&poll_timer, CLOCK_SECOND / 100);
  }

  if(ev & SYNC_LB_EV_JOINED) {
    struct tsch_neighbor *ts = tsch_queue_get_time_source();
    ever_joined = 1;
    cur_net = sync_lb_net_of_pan(frame802154_get_pan_id());
    printf("TSCH_JOINED node=%u net=%u pan=0x%04x ts=%u t_ms=%lu asn=%llu\n",
           node_id, cur_net, frame802154_get_pan_id(),
           ts != NULL ? sync_lb_id_of_lladdr(tsch_queue_get_nbr_address(ts)) : 0,
           sync_lb_now_ms(), sync_lb_asn());
  }
}
/*---------------------------------------------------------------------------*/
static void
start_bbm_handoff(void)
{
  uint8_t target = cur_net == 1 ? 2 : 1;

  printf("HANDOFF_START node=%u from=R%u to=R%u t_ms=%lu asn=%llu mode=bbm\n",
         node_id, cur_net, target, sync_lb_now_ms(), sync_lb_asn());
  handoff_active = 1;
  handoff_start_ms = sync_lb_now_ms();
  sync_lb_follow_valid = 0;
  sync_lb_target_pan = sync_lb_pan_of_net(target);
  /* Break: leave the TSCH network (RPL state is dropped on TSCH_LEFT) */
  tsch_disassociate();
}
/*---------------------------------------------------------------------------*/
/* Fast (10 ms) check of handoff / rejoin completion */
static void
check_completion(void)
{
  if(!can_send()) {
    return;
  }
  if(handoff_active) {
    handoff_active = 0;
    printf("HANDOFF_DONE node=%u net=%u t_ms=%lu asn=%llu join_ms=%lu\n",
           node_id, cur_net, sync_lb_now_ms(), sync_lb_asn(),
           sync_lb_now_ms() - handoff_start_ms);
    send_data();   /* first packet over the new path */
  }
  if(rejoin_pending) {
    rejoin_pending = 0;
    printf("REJOIN_DONE node=%u net=%u t_ms=%lu asn=%llu outage_ms=%lu\n",
           node_id, cur_net, sync_lb_now_ms(), sync_lb_asn(),
           sync_lb_now_ms() - left_ms);
    send_data();
  }
}
/*---------------------------------------------------------------------------*/
PROCESS_THREAD(sync_lb_node_process, ev, data)
{
  static struct etimer tick_timer;
  static struct etimer telem_timer;
  static struct etimer handoff_timer;
  static struct etimer reverse_timer;

  PROCESS_BEGIN();

  sync_lb_seed_random();
  sync_lb_notify_process = &sync_lb_node_process;
  home_net = sync_lb_home_net(node_id);
  cur_net = home_net;
  sync_lb_target_pan = sync_lb_pan_of_net(home_net);
  period_s = home_net == 1 ? SYNC_LB_R1_PERIOD_S : SYNC_LB_R2_PERIOD_S;

  printf("BOOT node=%u home=%u rate_s=%u t_ms=%lu\n",
         node_id, home_net, period_s, sync_lb_now_ms());

  simple_udp_register(&udp_conn, SYNC_LB_UDP_PORT, NULL, SYNC_LB_UDP_PORT, NULL);
  simple_udp_register(&telem_conn, SYNC_LB_TELEM_PORT, NULL, SYNC_LB_TELEM_PORT, NULL);
  simple_udp_register(&ctrl_conn, SYNC_LB_CTRL_PORT, NULL, SYNC_LB_CTRL_PORT, ctrl_rx_callback);
  NETSTACK_MAC.on();

  energest_flush();
  last_tx = energest_type_time(ENERGEST_TYPE_TRANSMIT);
  last_rx = energest_type_time(ENERGEST_TYPE_LISTEN);
  last_total = ENERGEST_GET_TOTAL_TIME();

  etimer_set(&tick_timer, CLOCK_SECOND);
  /* Random phase so that sensors do not transmit in lock-step */
  etimer_set(&send_timer, random_rand() % (period_s * CLOCK_SECOND) + 1);
  etimer_set(&telem_timer, SYNC_LB_TELEM_PERIOD_S * CLOCK_SECOND);
#if SYNC_LB_MODE == 0
  if(node_id == SYNC_LB_HANDOFF_NODE) {
    etimer_set(&handoff_timer, SYNC_LB_HANDOFF_TIME_S * CLOCK_SECOND - clock_time());
  }
#endif
#if SYNC_LB_REVERSE_TIME_S > 0
  etimer_set(&reverse_timer, SYNC_LB_REVERSE_TIME_S * CLOCK_SECOND - clock_time());
#endif

  while(1) {
    PROCESS_WAIT_EVENT();

    if(ev == PROCESS_EVENT_POLL) {
      handle_tsch_events();
    }

    if(ev != PROCESS_EVENT_TIMER) {
      continue;
    }

    if(data == &tick_timer) {
      etimer_reset(&tick_timer);
      if(sync_lb_events) {
        handle_tsch_events();
      }
      if(tsch_is_associated) {
        struct tsch_neighbor *ts = tsch_queue_get_time_source();
        if(ts != NULL) {
          linkaddr_copy(&last_ts, tsch_queue_get_nbr_address(ts));
          last_ts_valid = 1;
        }
      }
      check_completion();
    } else if(data == &poll_timer) {
      check_completion();
      if(handoff_active || rejoin_pending) {
        etimer_reset(&poll_timer);
      }
    } else if(data == &dis_timer) {
      /* The new parent answers a unicast DIS only once it is in the DODAG */
      if(!can_send() && dis_target != 0 && dis_tries < 40) {
        dis_tries++;
        send_dis_to(dis_target);
        etimer_reset(&dis_timer);
      } else {
        dis_target = 0;
      }
    } else if(data == &switch_timer) {
      if(sw_pending) {
        if(sync_lb_asn() < sw_target_asn) {
          arm_switch_timer();
        } else {
          do_switch();
        }
      }
    } else if(data == &send_timer) {
      etimer_set(&send_timer, period_s * CLOCK_SECOND);
      send_data();
    } else if(data == &telem_timer) {
      etimer_reset(&telem_timer);
      telemetry();
    } else if(data == &handoff_timer) {
      start_bbm_handoff();
    } else if(data == &reverse_timer) {
      period_s = home_net == 1 ? SYNC_LB_R2_PERIOD_S : SYNC_LB_R1_PERIOD_S;
      printf("RATE_CHANGE node=%u rate_s=%u t_ms=%lu\n", node_id, period_s, sync_lb_now_ms());
      etimer_set(&send_timer, random_rand() % (period_s * CLOCK_SECOND) + 1);
    }
  }

  PROCESS_END();
}
/*---------------------------------------------------------------------------*/
