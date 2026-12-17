/*
 * tsch-sync-lb: TSCH coordinator + RPL DODAG root firmware (R1 and R2).
 *
 * Mote SYNC_LB_ROOT_R1_ID runs R1 (PAN SYNC_LB_PAN_R1), mote
 * SYNC_LB_ROOT_R2_ID runs R2 (PAN SYNC_LB_PAN_R2).
 *
 * SYNC_LB_MODE 0 (baseline): R2 starts after a seed-dependent random delay
 * and from a shifted ASN -> independent, unsynchronized networks.
 *
 * SYNC_LB_MODE 1 (synchronized): the root is the border router of the SDN
 * controller, reachable over a wired backbone (modelled by the Cooja serial
 * line). Both roots start TSCH on the same controller START command, i.e. at
 * the same instant and from ASN 0, which aligns their slot boundaries and
 * ASNs. Serial commands from the controller:
 *   START                               start TSCH coordinator + RPL root
 *   PROBE <seq>                         report network time (SYNC_REPORT)
 *   LINK <node> <opt> <peer> <ts> <ch>  install dedicated cell (opt 1 TX, 2 RX)
 *   UNLINK <node> <ts> <ch>             remove dedicated cell
 *   SWITCH <node> <net> <parent> <asn>  make-before-break switch at ASN
 * Commands addressed to another node are forwarded in-band over UDP.
 *
 * Log lines (one event per line, key=value):
 *   ROOT_START root=<net> node=<id> pan=<hex> t_ms=<ms> asn=<asn>
 *   DATA_RX root=<net> src=<id> seq=<n> t_ms=<ms> asn=<asn> hops=<h> tx_t=<ms>
 *   ROOT_STAT root=<net> t_ms=<ms> asn=<asn> rx_total=<n> rx_window=<n>
 *   SYNC_REPORT root=<net> seq=<n> asn=<asn> nt_us=<us>
 *   TELEM_RX root=<net> node=<id> net=<n> parent=<id> rate_s=<s> q_occ=<n>
 *            q_drop=<n> cell_util=<%> dc=<%>
 *   CTRL_FWD root=<net> type=<t> node=<id> ok=<0|1>
 *   CTRL_ACK root=<net> node=<id> type=<t> b=<n> c=<n> d=<n> asn=<asn>
 */
#include "contiki.h"
#include "sys/node-id.h"
#include "lib/random.h"
#include "dev/serial-line.h"
#include "net/routing/routing.h"
#include "net/netstack.h"
#include "net/ipv6/simple-udp.h"
#include "net/ipv6/uip.h"
#include "net/ipv6/uip-ds6.h"
#include "net/mac/tsch/tsch.h"
#include "net/mac/framer/frame802154.h"
#include "sync-lb-common.h"

#include <stdio.h>
#include <string.h>

PROCESS(sync_lb_root_process, "tsch-sync-lb root");
AUTOSTART_PROCESSES(&sync_lb_root_process);

static struct simple_udp_connection udp_conn;
static struct simple_udp_connection telem_conn;
static struct simple_udp_connection ctrl_conn;
static uint8_t my_net;
static uint16_t my_pan;
static uint8_t started;
static rtimer_clock_t epoch_rtimer;
static uint32_t rx_total;
static uint32_t rx_window;

/*---------------------------------------------------------------------------*/
static void
data_rx_callback(struct simple_udp_connection *c,
                 const uip_ipaddr_t *sender_addr, uint16_t sender_port,
                 const uip_ipaddr_t *receiver_addr, uint16_t receiver_port,
                 const uint8_t *data, uint16_t datalen)
{
  struct sync_lb_payload p;
  unsigned hops;

  if(datalen != sizeof(p)) {
    return;
  }
  memcpy(&p, data, sizeof(p));
  /* Senders use the default hop limit; every forwarder decrements it once */
  hops = (unsigned)(uip_ds6_if.cur_hop_limit - UIP_IP_BUF->ttl) + 1;
  rx_total++;
  rx_window++;
  printf("DATA_RX root=%u src=%u seq=%lu t_ms=%lu asn=%llu hops=%u tx_t=%lu\n",
         my_net, p.src, (unsigned long)p.seq, sync_lb_now_ms(), sync_lb_asn(),
         hops, (unsigned long)p.tx_ms);
}
/*---------------------------------------------------------------------------*/
static void
telem_rx_callback(struct simple_udp_connection *c,
                  const uip_ipaddr_t *sender_addr, uint16_t sender_port,
                  const uip_ipaddr_t *receiver_addr, uint16_t receiver_port,
                  const uint8_t *data, uint16_t datalen)
{
  struct sync_lb_telem t;

  if(datalen != sizeof(t)) {
    return;
  }
  memcpy(&t, data, sizeof(t));
  printf("TELEM_RX root=%u node=%u net=%u parent=%u rate_s=%u q_occ=%u q_drop=%u"
         " cell_util=%u.%02u dc=%u.%02u\n",
         my_net, t.node, t.net, t.parent, t.rate_s, t.q_occ, t.q_drop,
         t.cell_util_bp / 100, t.cell_util_bp % 100, t.dc_bp / 100, t.dc_bp % 100);
}
/*---------------------------------------------------------------------------*/
static void
ctrl_rx_callback(struct simple_udp_connection *c,
                 const uip_ipaddr_t *sender_addr, uint16_t sender_port,
                 const uip_ipaddr_t *receiver_addr, uint16_t receiver_port,
                 const uint8_t *data, uint16_t datalen)
{
  struct sync_lb_ctrl m;

  if(datalen != sizeof(m)) {
    return;
  }
  memcpy(&m, data, sizeof(m));
  if(m.type == SYNC_LB_CTRL_ACK) {
    printf("CTRL_ACK root=%u node=%u type=%u b=%u c=%u d=%u asn=%lu\n",
           my_net, m.node, m.a2, m.b, m.c, m.d, (unsigned long)m.asn);
  }
}
/*---------------------------------------------------------------------------*/
static void
start_network(void)
{
  NETSTACK_ROUTING.root_start();
  tsch_set_coordinator(1);
  /* turn_on() runs tsch_start_coordinator() synchronously (slot 0 starts at
   * RTIMER_NOW()) and installs the compile-time PAN; override it before the
   * first EB, which is sent >= 100 ms later. */
  epoch_rtimer = RTIMER_NOW();
  NETSTACK_MAC.on();
  frame802154_set_pan_id(my_pan);
  sync_lb_apply_shared_cell(my_net);
  started = 1;
  printf("ROOT_START root=%u node=%u pan=0x%04x t_ms=%lu asn=%llu\n",
         my_net, node_id, my_pan, sync_lb_now_ms(), sync_lb_asn());
}
/*---------------------------------------------------------------------------*/
static void
forward(struct sync_lb_ctrl *m)
{
  uip_ipaddr_t dest;
  int ok = 0;

  if(m->node == node_id) {
    /* Command for the root itself: apply locally */
    if(m->type == SYNC_LB_CTRL_LINK) {
      ok = sync_lb_add_dedicated_link(m->a, m->b, m->c, m->d);
      printf("PRE_RESERVE node=%u opt=%u peer=%u ts=%u ch=%u asn=%llu ok=%d\n",
             node_id, m->a, m->b, m->c, m->d, sync_lb_asn(), ok);
    } else if(m->type == SYNC_LB_CTRL_UNLINK) {
      ok = sync_lb_remove_dedicated_link(m->c, m->d);
      printf("UNLINK node=%u ts=%u ch=%u ok=%d\n", node_id, m->c, m->d, ok);
    }
    return;
  }
  sync_lb_ipaddr_of_id(m->node, UIP_DS6_DEFAULT_PREFIX, &dest);
  simple_udp_sendto(&ctrl_conn, m, sizeof(*m), &dest);
  ok = 1;
  printf("CTRL_FWD root=%u type=%u node=%u ok=%d\n", my_net, m->type, m->node, ok);
}
/*---------------------------------------------------------------------------*/
static void
handle_serial(const char *line)
{
  struct sync_lb_ctrl m;
  unsigned n, a, b, c, d;
  unsigned long asn;

  memset(&m, 0, sizeof(m));
  if(!strcmp(line, "START")) {
    if(!started) {
      start_network();
    }
  } else if(sscanf(line, "PROBE %u", &n) == 1) {
    printf("SYNC_REPORT root=%u seq=%u asn=%llu nt_us=%llu\n", my_net, n, sync_lb_asn(),
           (unsigned long long)(RTIMER_NOW() - epoch_rtimer));
  } else if(sscanf(line, "LINK %u %u %u %u %u", &n, &a, &b, &c, &d) == 5) {
    m.type = SYNC_LB_CTRL_LINK;
    m.node = n; m.a = a; m.b = b; m.c = c; m.d = d;
    forward(&m);
  } else if(sscanf(line, "UNLINK %u %u %u", &n, &c, &d) == 3) {
    m.type = SYNC_LB_CTRL_UNLINK;
    m.node = n; m.c = c; m.d = d;
    forward(&m);
  } else if(sscanf(line, "SWITCH %u %u %u %lu", &n, &a, &b, &asn) == 4) {
    m.type = SYNC_LB_CTRL_SWITCH;
    m.node = n; m.a = a; m.b = b; m.asn = asn;
    forward(&m);
  }
}
/*---------------------------------------------------------------------------*/
PROCESS_THREAD(sync_lb_root_process, ev, data)
{
  static struct etimer timer;

  PROCESS_BEGIN();

  sync_lb_seed_random();
  my_net = sync_lb_home_net(node_id);
  my_pan = sync_lb_pan_of_net(my_net);
  sync_lb_target_pan = my_pan;

  simple_udp_register(&udp_conn, SYNC_LB_UDP_PORT, NULL, SYNC_LB_UDP_PORT, data_rx_callback);
  simple_udp_register(&telem_conn, SYNC_LB_TELEM_PORT, NULL, SYNC_LB_TELEM_PORT, telem_rx_callback);
  simple_udp_register(&ctrl_conn, SYNC_LB_CTRL_PORT, NULL, SYNC_LB_CTRL_PORT, ctrl_rx_callback);

#if SYNC_LB_MODE == 0
  if(my_net == 2) {
    /* Unsynchronized baseline: random start offset (ms granularity, hence
     * also a random sub-slot misalignment) and an independent ASN origin. */
    etimer_set(&timer, (SYNC_LB_R2_START_MIN_MS
                        + random_rand() % SYNC_LB_R2_START_SPAN_MS) * CLOCK_SECOND / 1000);
    PROCESS_WAIT_EVENT_UNTIL(etimer_expired(&timer));
    TSCH_ASN_INIT(tsch_current_asn, 0, SYNC_LB_R2_ASN_OFFSET + random_rand() % 1000);
  }
  start_network();
#endif /* SYNC_LB_MODE == 0 */

  etimer_set(&timer, SYNC_LB_ROOT_STAT_PERIOD_S * CLOCK_SECOND);
  while(1) {
    PROCESS_WAIT_EVENT();
    if(ev == serial_line_event_message && data != NULL) {
      handle_serial((const char *)data);
    } else if(ev == PROCESS_EVENT_TIMER && data == &timer) {
      etimer_reset(&timer);
      printf("ROOT_STAT root=%u t_ms=%lu asn=%llu rx_total=%lu rx_window=%lu\n",
             my_net, sync_lb_now_ms(), sync_lb_asn(),
             (unsigned long)rx_total, (unsigned long)rx_window);
      rx_window = 0;
    }
  }

  PROCESS_END();
}
/*---------------------------------------------------------------------------*/
