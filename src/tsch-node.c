/*
 * tsch-sync-lb: sensor firmware.
 *
 * - Joins its home network (odd IDs -> R1, even IDs -> R2) via the run-time
 *   PAN filter in sync-lb-common.c.
 * - Sends one UDP packet to the current DODAG root every SYNC_LB_R1_PERIOD_S
 *   or SYNC_LB_R2_PERIOD_S seconds (by home network; the rate is an
 *   application property and does not change after a handoff).
 * - Node SYNC_LB_HANDOFF_NODE performs a standard break-before-make handoff
 *   at SYNC_LB_HANDOFF_TIME_S: leave the current TSCH network and RPL DODAG,
 *   scan for an EB of the target PAN, resynchronize, rejoin RPL.
 * - Any other node that loses its network follows its previous time source
 *   (subtree follow), i.e. accepts that neighbor's EB whatever its PAN.
 *
 * Log lines (one event per line, key=value):
 *   BOOT node=<id> home=<net> rate_s=<s> t_ms=<ms>
 *   DATA_TX node=<id> seq=<n> net=<net> t_ms=<ms> sent=<0|1>
 *   TELEM node=<id> net=<net> parent=<id> q_drop=<n> rate_s=<s>
 *         dc_tx=<%> dc_rx=<%> asn=<asn> t_ms=<ms> rej_eb=<n>
 *   TSCH_JOINED node=<id> net=<net> pan=<hex> ts=<id> t_ms=<ms> asn=<asn>
 *   TSCH_LEFT node=<id> net=<net> t_ms=<ms> follow=<id|0>
 * t_ms is the mote-local clock (ms since mote boot); analysis uses the Cooja
 * log timestamp (global simulation time) instead.
 *
 *   HANDOFF_START node=<id> from=R<net> to=R<net> t_ms=<ms> asn=<asn>
 *   HANDOFF_DONE node=<id> net=<net> t_ms=<ms> asn=<asn> join_ms=<ms>
 *   REJOIN_DONE node=<id> net=<net> t_ms=<ms> asn=<asn> outage_ms=<ms>
 */
#include "contiki.h"
#include "sys/node-id.h"
#include "sys/energest.h"
#include "lib/random.h"
#include "net/routing/routing.h"
#include "net/routing/rpl-lite/rpl.h"
#include "net/netstack.h"
#include "net/ipv6/simple-udp.h"
#include "net/mac/tsch/tsch.h"
#include "net/mac/framer/frame802154.h"
#include "sync-lb-common.h"

#include <stdio.h>
#include <string.h>

PROCESS(sync_lb_node_process, "tsch-sync-lb node");
AUTOSTART_PROCESSES(&sync_lb_node_process);

static struct simple_udp_connection udp_conn;
static uint8_t home_net;
static uint8_t cur_net;
static uint16_t period_s;
static uint32_t seq;
static uint32_t q_drop;

static linkaddr_t last_ts;
static uint8_t last_ts_valid;
static uint8_t ever_joined;

static uint8_t handoff_active;
static unsigned long handoff_start_ms;
static uint8_t rejoin_pending;
static unsigned long left_ms;

static uint64_t last_tx, last_rx, last_total;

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
fully_joined(void)
{
  return tsch_is_associated
         && frame802154_get_pan_id() == sync_lb_target_pan
         && NETSTACK_ROUTING.node_is_reachable();
}
/*---------------------------------------------------------------------------*/
static void
print_pct(const char *key, uint64_t part, uint64_t total)
{
  unsigned long bp = total ? (unsigned long)(part * 10000 / total) : 0;
  printf(" %s=%lu.%02lu", key, bp / 100, bp % 100);
}
/*---------------------------------------------------------------------------*/
static void
telemetry(void)
{
  uint64_t tx, rx, total;

  energest_flush();
  tx = energest_type_time(ENERGEST_TYPE_TRANSMIT);
  rx = energest_type_time(ENERGEST_TYPE_LISTEN);
  total = ENERGEST_GET_TOTAL_TIME();

  printf("TELEM node=%u net=%u parent=%u q_drop=%lu rate_s=%u",
         node_id, cur_net, parent_id(), (unsigned long)q_drop, period_s);
  print_pct("dc_tx", tx - last_tx, total - last_total);
  print_pct("dc_rx", rx - last_rx, total - last_total);
  printf(" asn=%llu t_ms=%lu rej_eb=%lu\n", sync_lb_asn(), sync_lb_now_ms(),
         (unsigned long)sync_lb_rejected_ebs);

  last_tx = tx;
  last_rx = rx;
  last_total = total;
}
/*---------------------------------------------------------------------------*/
static void
send_data(void)
{
  struct sync_lb_payload p;
  uip_ipaddr_t dest;
  int sent = 0;

  seq++;
  if(fully_joined() && NETSTACK_ROUTING.get_root_ipaddr(&dest)) {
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
start_handoff(void)
{
  uint8_t target = cur_net == 1 ? 2 : 1;

  printf("HANDOFF_START node=%u from=R%u to=R%u t_ms=%lu asn=%llu\n",
         node_id, cur_net, target, sync_lb_now_ms(), sync_lb_asn());
  handoff_active = 1;
  handoff_start_ms = sync_lb_now_ms();
  sync_lb_follow_valid = 0;
  sync_lb_target_pan = sync_lb_pan_of_net(target);
  /* Break: leave the TSCH network (RPL state is dropped on TSCH_LEFT) */
  tsch_disassociate();
}
/*---------------------------------------------------------------------------*/
PROCESS_THREAD(sync_lb_node_process, ev, data)
{
  static struct etimer tick_timer;
  static struct etimer send_timer;
  static struct etimer telem_timer;
  static struct etimer handoff_timer;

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
  NETSTACK_MAC.on();

  energest_flush();
  last_tx = energest_type_time(ENERGEST_TYPE_TRANSMIT);
  last_rx = energest_type_time(ENERGEST_TYPE_LISTEN);
  last_total = ENERGEST_GET_TOTAL_TIME();

  etimer_set(&tick_timer, CLOCK_SECOND);
  /* Random phase so that sensors do not transmit in lock-step */
  etimer_set(&send_timer, random_rand() % (period_s * CLOCK_SECOND) + 1);
  etimer_set(&telem_timer, SYNC_LB_TELEM_PERIOD_S * CLOCK_SECOND);
  if(node_id == SYNC_LB_HANDOFF_NODE) {
    etimer_set(&handoff_timer, SYNC_LB_HANDOFF_TIME_S * CLOCK_SECOND - clock_time());
  }

  while(1) {
    PROCESS_WAIT_EVENT();

    if(ev == PROCESS_EVENT_POLL) {
      handle_tsch_events();
    }

    if(ev == PROCESS_EVENT_TIMER && data == &tick_timer) {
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
      if(handoff_active && fully_joined()) {
        handoff_active = 0;
        printf("HANDOFF_DONE node=%u net=%u t_ms=%lu asn=%llu join_ms=%lu\n",
               node_id, cur_net, sync_lb_now_ms(), sync_lb_asn(),
               sync_lb_now_ms() - handoff_start_ms);
      }
      if(rejoin_pending && fully_joined()) {
        rejoin_pending = 0;
        printf("REJOIN_DONE node=%u net=%u t_ms=%lu asn=%llu outage_ms=%lu\n",
               node_id, cur_net, sync_lb_now_ms(), sync_lb_asn(),
               sync_lb_now_ms() - left_ms);
      }
    }

    if(ev == PROCESS_EVENT_TIMER && data == &send_timer) {
      etimer_set(&send_timer, period_s * CLOCK_SECOND);
      send_data();
    }

    if(ev == PROCESS_EVENT_TIMER && data == &telem_timer) {
      etimer_reset(&telem_timer);
      telemetry();
    }

    if(ev == PROCESS_EVENT_TIMER && data == &handoff_timer) {
      start_handoff();
    }
  }

  PROCESS_END();
}
/*---------------------------------------------------------------------------*/
