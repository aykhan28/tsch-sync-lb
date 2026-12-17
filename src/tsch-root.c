/*
 * tsch-sync-lb: TSCH coordinator + RPL DODAG root firmware (R1 and R2).
 *
 * Mote SYNC_LB_ROOT_R1_ID runs R1 (PAN SYNC_LB_PAN_R1), mote
 * SYNC_LB_ROOT_R2_ID runs R2 (PAN SYNC_LB_PAN_R2). R2 starts after a
 * seed-dependent random delay and from a shifted ASN, so the two networks
 * have independent, unsynchronized slot boundaries and ASN references.
 *
 * Log lines (one event per line, key=value):
 *   ROOT_START root=<net> node=<id> pan=<hex> t_ms=<ms> asn=<asn>
 *   DATA_RX root=<net> src=<id> seq=<n> t_ms=<ms> asn=<asn> hops=<h> tx_t=<ms>
 *   ROOT_STAT root=<net> t_ms=<ms> asn=<asn> rx_total=<n> rx_window=<n>
 */
#include "contiki.h"
#include "sys/node-id.h"
#include "lib/random.h"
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
static uint8_t my_net;
static uint32_t rx_total;
static uint32_t rx_window;

/*---------------------------------------------------------------------------*/
static void
udp_rx_callback(struct simple_udp_connection *c,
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
PROCESS_THREAD(sync_lb_root_process, ev, data)
{
  static struct etimer timer;
  static uint16_t pan; /* must survive PROCESS_WAIT */

  PROCESS_BEGIN();

  sync_lb_seed_random();
  my_net = sync_lb_home_net(node_id);
  pan = sync_lb_pan_of_net(my_net);
  sync_lb_target_pan = pan;

  if(my_net == 2) {
    /* Unsynchronized baseline: random start offset (ms granularity, hence
     * also a random sub-slot misalignment) and an independent ASN origin. */
    etimer_set(&timer, (SYNC_LB_R2_START_MIN_MS
                        + random_rand() % SYNC_LB_R2_START_SPAN_MS) * CLOCK_SECOND / 1000);
    PROCESS_WAIT_EVENT_UNTIL(etimer_expired(&timer));
    TSCH_ASN_INIT(tsch_current_asn, 0, SYNC_LB_R2_ASN_OFFSET + random_rand() % 1000);
  }

  NETSTACK_ROUTING.root_start();
  tsch_set_coordinator(1);
  /* turn_on() runs tsch_start_coordinator() synchronously, which installs the
   * compile-time PAN; override it before the first EB (sent >= 100 ms later). */
  NETSTACK_MAC.on();
  frame802154_set_pan_id(pan);

  printf("ROOT_START root=%u node=%u pan=0x%04x t_ms=%lu asn=%llu\n",
         my_net, node_id, pan, sync_lb_now_ms(), sync_lb_asn());

  simple_udp_register(&udp_conn, SYNC_LB_UDP_PORT, NULL, SYNC_LB_UDP_PORT, udp_rx_callback);

  etimer_set(&timer, SYNC_LB_ROOT_STAT_PERIOD_S * CLOCK_SECOND);
  while(1) {
    PROCESS_WAIT_EVENT_UNTIL(etimer_expired(&timer));
    etimer_reset(&timer);
    printf("ROOT_STAT root=%u t_ms=%lu asn=%llu rx_total=%lu rx_window=%lu\n",
           my_net, sync_lb_now_ms(), sync_lb_asn(),
           (unsigned long)rx_total, (unsigned long)rx_window);
    rx_window = 0;
  }

  PROCESS_END();
}
/*---------------------------------------------------------------------------*/
