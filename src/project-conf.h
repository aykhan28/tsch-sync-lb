/*
 * tsch-sync-lb: shared build configuration for root and sensor firmware.
 *
 * Every SYNC_LB_* macro can be overridden from the command line, e.g.
 *   make tsch-node.cooja TARGET=cooja DEFINES=SYNC_LB_N_CHANNELS=16
 */
#ifndef PROJECT_CONF_H_
#define PROJECT_CONF_H_

/*---------------------------------------------------------------------------*/
/* Experiment profile (default = fixed, comparable assignment profile)       */
/*---------------------------------------------------------------------------*/
/* Number of hopping channels: 4 (Contiki-NG default, fast) or 16 (realistic) */
#ifndef SYNC_LB_N_CHANNELS
#define SYNC_LB_N_CHANNELS 4
#endif

/* Length of the 6TiSCH minimal slotframe (one shared cell per slotframe) */
#ifndef SYNC_LB_SLOTFRAME_LEN
#define SYNC_LB_SLOTFRAME_LEN 7
#endif

/* Enhanced Beacon period (seconds); also the upper bound used by TSCH-RPL */
#ifndef SYNC_LB_EB_PERIOD_S
#define SYNC_LB_EB_PERIOD_S 4
#endif

/* Topology roles (Cooja mote IDs). Odd sensors belong to R1, even to R2. */
#define SYNC_LB_ROOT_R1_ID 13
#define SYNC_LB_ROOT_R2_ID 14
#define SYNC_LB_PAN_R1 0x5101
#define SYNC_LB_PAN_R2 0x5102

/* Load imbalance: application period per home network (seconds) */
#ifndef SYNC_LB_R1_PERIOD_S
#define SYNC_LB_R1_PERIOD_S 30
#endif
#ifndef SYNC_LB_R2_PERIOD_S
#define SYNC_LB_R2_PERIOD_S 10
#endif

/* Baseline break-before-make handoff */
#ifndef SYNC_LB_HANDOFF_NODE
#define SYNC_LB_HANDOFF_NODE 4
#endif
#ifndef SYNC_LB_HANDOFF_TIME_S
#define SYNC_LB_HANDOFF_TIME_S 450
#endif

/* Unsynchronized start of R2: delayed start window and ASN offset */
#ifndef SYNC_LB_R2_START_MIN_MS
#define SYNC_LB_R2_START_MIN_MS 2000
#endif
#ifndef SYNC_LB_R2_START_SPAN_MS
#define SYNC_LB_R2_START_SPAN_MS 3000
#endif
#ifndef SYNC_LB_R2_ASN_OFFSET
#define SYNC_LB_R2_ASN_OFFSET 1000000UL
#endif

#define SYNC_LB_UDP_PORT 5678
#define SYNC_LB_TELEM_PERIOD_S 30
#define SYNC_LB_ROOT_STAT_PERIOD_S 30

/*---------------------------------------------------------------------------*/
/* TSCH                                                                      */
/*---------------------------------------------------------------------------*/
#if SYNC_LB_N_CHANNELS == 16
#define TSCH_CONF_DEFAULT_HOPPING_SEQUENCE TSCH_HOPPING_SEQUENCE_16_16
#elif SYNC_LB_N_CHANNELS == 4
#define TSCH_CONF_DEFAULT_HOPPING_SEQUENCE TSCH_HOPPING_SEQUENCE_4_4
#else
#error "SYNC_LB_N_CHANNELS must be 4 or 16"
#endif

#define TSCH_SCHEDULE_CONF_DEFAULT_LENGTH SYNC_LB_SLOTFRAME_LEN
#define TSCH_CONF_AUTOSTART 0
#define TSCH_CONF_EB_PERIOD (SYNC_LB_EB_PERIOD_S * CLOCK_SECOND)
#define TSCH_CONF_MAX_EB_PERIOD (SYNC_LB_EB_PERIOD_S * CLOCK_SECOND)
#define TSCH_CONF_KEEPALIVE_TIMEOUT (8 * CLOCK_SECOND)
#define TSCH_CONF_MAX_KEEPALIVE_TIMEOUT (15 * CLOCK_SECOND)
#define TSCH_CONF_DESYNC_THRESHOLD (2 * TSCH_CONF_MAX_KEEPALIVE_TIMEOUT)

/*
 * Network isolation: the stock filter (TSCH_JOIN_MY_PANID_ONLY) compares
 * against the compile-time IEEE802154_PANID, which cannot change at run time.
 * It is disabled and replaced by a run-time PAN filter implemented in the
 * joining callback (see sync-lb-common.c).
 */
#define TSCH_CONF_JOIN_MY_PANID_ONLY 0
#define TSCH_CALLBACK_JOINING_NETWORK sync_lb_tsch_joining_network
#define TSCH_CALLBACK_LEAVING_NETWORK sync_lb_tsch_leaving_network
#define IEEE802154_CONF_PANID SYNC_LB_PAN_R1

/*---------------------------------------------------------------------------*/
/* Misc                                                                      */
/*---------------------------------------------------------------------------*/
#define ENERGEST_CONF_ON 1
#define SICSLOWPAN_CONF_FRAG 0
#define UIP_CONF_BUFFER_SIZE 160

#ifndef SYNC_LB_LOG_LEVEL_RPL
#define SYNC_LB_LOG_LEVEL_RPL LOG_LEVEL_WARN
#endif
#define LOG_CONF_LEVEL_RPL      SYNC_LB_LOG_LEVEL_RPL
#define LOG_CONF_LEVEL_TCPIP    LOG_LEVEL_WARN
#define LOG_CONF_LEVEL_IPV6     LOG_LEVEL_WARN
#define LOG_CONF_LEVEL_6LOWPAN  LOG_LEVEL_WARN
#define LOG_CONF_LEVEL_MAC      LOG_LEVEL_WARN
#define LOG_CONF_LEVEL_FRAMER   LOG_LEVEL_WARN
#define TSCH_LOG_CONF_PER_SLOT  0

#endif /* PROJECT_CONF_H_ */
