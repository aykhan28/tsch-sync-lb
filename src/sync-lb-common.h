/*
 * tsch-sync-lb: helpers shared by root and sensor firmware.
 */
#ifndef SYNC_LB_COMMON_H_
#define SYNC_LB_COMMON_H_

#include "contiki.h"
#include "net/linkaddr.h"
#include "net/ipv6/uip.h"

/* Application payload carried in every UDP data packet */
struct sync_lb_payload {
  uint16_t src;
  uint32_t seq;
  uint32_t tx_ms;
} __attribute__((packed));

/* SDN control message (root -> node on SYNC_LB_CTRL_PORT, ACK node -> root) */
#define SYNC_LB_CTRL_LINK    1  /* a=options(1 TX, 2 RX), b=peer, c=timeslot, d=channel offset */
#define SYNC_LB_CTRL_UNLINK  2  /* c=timeslot, d=channel offset */
#define SYNC_LB_CTRL_SWITCH  3  /* a=target net, b=new parent, asn=target ASN */
#define SYNC_LB_CTRL_ACK    10  /* echo of the acknowledged command (a..asn), type in a2 */
struct sync_lb_ctrl {
  uint8_t type;
  uint8_t a;
  uint8_t a2;
  uint16_t node;
  uint16_t b;
  uint16_t c;
  uint16_t d;
  uint32_t asn;
} __attribute__((packed));

/* In-band telemetry (node -> root on SYNC_LB_TELEM_PORT) */
struct sync_lb_telem {
  uint16_t node;
  uint8_t net;
  uint16_t parent;
  uint16_t rate_s;
  uint16_t q_occ;
  uint16_t q_drop;
  uint16_t cell_util_bp;   /* basis points (1/100 %) */
  uint16_t dc_bp;          /* radio duty cycle TX+RX, basis points */
} __attribute__((packed));

/* Event flags raised from TSCH callbacks, consumed in application context */
#define SYNC_LB_EV_JOINED 0x01
#define SYNC_LB_EV_LEFT   0x02

/* PAN accepted by the run-time EB filter */
extern uint16_t sync_lb_target_pan;
/* Accept an EB from any PAN if it comes from this neighbor (subtree follow) */
extern uint8_t sync_lb_follow_valid;
extern linkaddr_t sync_lb_follow_addr;
/* Number of EBs rejected by the run-time PAN filter */
extern uint32_t sync_lb_rejected_ebs;
/* Pending event flags and the process to poll when they change */
extern volatile uint8_t sync_lb_events;
extern struct process *sync_lb_notify_process;

/* Network index (1 or 2) for a PAN ID, 0 if unknown */
uint8_t sync_lb_net_of_pan(uint16_t pan);
uint16_t sync_lb_pan_of_net(uint8_t net);
/* Home network of a sensor (odd IDs -> R1, even IDs -> R2) */
uint8_t sync_lb_home_net(uint16_t id);
/* Node ID encoded in a Cooja link-layer address */
uint16_t sync_lb_id_of_lladdr(const linkaddr_t *addr);
/* Cooja link-layer address / IPv6 address (prefix 0xfe80 or 0xfd00) of a node */
void sync_lb_lladdr_of_id(uint16_t id, linkaddr_t *addr);
void sync_lb_ipaddr_of_id(uint16_t id, uint16_t prefix, uip_ipaddr_t *addr);
/* Simulation time in milliseconds (mote-local clock) */
unsigned long sync_lb_now_ms(void);
/* Current ASN as a 64-bit integer */
unsigned long long sync_lb_asn(void);
/* Seed the PRNG from node ID and the (seed-dependent) boot time */
void sync_lb_seed_random(void);

/* Channel offset of the shared (minimal) cell of a network */
uint16_t sync_lb_shared_choff(uint8_t net);
/* Move the shared cell to the network's partition (no-op when unpartitioned) */
void sync_lb_apply_shared_cell(uint8_t net);
/* Dedicated cells in slotframe SYNC_LB_DEDICATED_SF_HANDLE */
int sync_lb_add_dedicated_link(uint8_t options, uint16_t peer, uint16_t ts, uint16_t ch);
int sync_lb_remove_dedicated_link(uint16_t ts, uint16_t ch);

/* TSCH callbacks (see TSCH_CALLBACK_* in project-conf.h) */
void sync_lb_tsch_joining_network(void);
void sync_lb_tsch_leaving_network(void);

#endif /* SYNC_LB_COMMON_H_ */
