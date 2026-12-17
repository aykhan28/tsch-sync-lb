/*
 * tsch-sync-lb: helpers shared by root and sensor firmware.
 */
#ifndef SYNC_LB_COMMON_H_
#define SYNC_LB_COMMON_H_

#include "contiki.h"
#include "net/linkaddr.h"

/* Application payload carried in every UDP data packet */
struct sync_lb_payload {
  uint16_t src;
  uint32_t seq;
  uint32_t tx_ms;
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
/* Simulation time in milliseconds */
unsigned long sync_lb_now_ms(void);
/* Current ASN as a 64-bit integer */
unsigned long long sync_lb_asn(void);
/* Seed the PRNG from node ID and the (seed-dependent) boot time */
void sync_lb_seed_random(void);

/* TSCH callbacks (see TSCH_CALLBACK_* in project-conf.h) */
void sync_lb_tsch_joining_network(void);
void sync_lb_tsch_leaving_network(void);

#endif /* SYNC_LB_COMMON_H_ */
