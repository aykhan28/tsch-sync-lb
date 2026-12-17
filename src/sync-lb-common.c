/*
 * tsch-sync-lb: run-time PAN filter and shared helpers.
 *
 * Two TSCH networks (R1, R2) share the same channels but use different PAN
 * IDs. Contiki-NG only offers a compile-time PAN filter, so association is
 * accepted or rejected here, in TSCH_CALLBACK_JOINING_NETWORK:
 *   - accept if the EB PAN equals sync_lb_target_pan, or
 *   - accept if the EB comes from sync_lb_follow_addr (the node's previous
 *     time source), which lets an orphaned subtree follow its parent.
 * A rejected association is undone with tsch_disassociate() before slot
 * operation starts, so the node simply keeps scanning.
 */
#include "contiki.h"
#include "sys/node-id.h"
#include "lib/random.h"
#include "net/mac/tsch/tsch.h"
#include "net/mac/framer/frame802154.h"
#include "sync-lb-common.h"

uint16_t sync_lb_target_pan = IEEE802154_PANID;
uint8_t sync_lb_follow_valid;
linkaddr_t sync_lb_follow_addr;
uint32_t sync_lb_rejected_ebs;
volatile uint8_t sync_lb_events;
struct process *sync_lb_notify_process;

/*---------------------------------------------------------------------------*/
uint8_t
sync_lb_net_of_pan(uint16_t pan)
{
  return pan == SYNC_LB_PAN_R1 ? 1 : (pan == SYNC_LB_PAN_R2 ? 2 : 0);
}
/*---------------------------------------------------------------------------*/
uint16_t
sync_lb_pan_of_net(uint8_t net)
{
  return net == 2 ? SYNC_LB_PAN_R2 : SYNC_LB_PAN_R1;
}
/*---------------------------------------------------------------------------*/
uint8_t
sync_lb_home_net(uint16_t id)
{
  if(id == SYNC_LB_ROOT_R1_ID) {
    return 1;
  }
  if(id == SYNC_LB_ROOT_R2_ID) {
    return 2;
  }
  return (id % 2) ? 1 : 2;
}
/*---------------------------------------------------------------------------*/
uint16_t
sync_lb_id_of_lladdr(const linkaddr_t *addr)
{
  return addr == NULL ? 0 : addr->u8[LINKADDR_SIZE - 1];
}
/*---------------------------------------------------------------------------*/
unsigned long
sync_lb_now_ms(void)
{
  return (unsigned long)((uint64_t)clock_time() * 1000 / CLOCK_SECOND);
}
/*---------------------------------------------------------------------------*/
unsigned long long
sync_lb_asn(void)
{
  return ((unsigned long long)tsch_current_asn.ms1b << 32) | tsch_current_asn.ls4b;
}
/*---------------------------------------------------------------------------*/
void
sync_lb_seed_random(void)
{
  /* Cooja boots motes at seed-dependent random times, so RTIMER_NOW()
   * makes every random stream depend on the simulation seed. */
  RANDOM_PRNG.seed(((uint64_t)RTIMER_NOW() << 16) ^ ((uint64_t)node_id << 48) ^ node_id);
}
/*---------------------------------------------------------------------------*/
static void
notify(uint8_t ev)
{
  sync_lb_events |= ev;
  if(sync_lb_notify_process != NULL) {
    process_poll(sync_lb_notify_process);
  }
}
/*---------------------------------------------------------------------------*/
void
sync_lb_tsch_joining_network(void)
{
  uint16_t pan = frame802154_get_pan_id();
  struct tsch_neighbor *ts = tsch_queue_get_time_source();
  const linkaddr_t *ts_addr = ts != NULL ? tsch_queue_get_nbr_address(ts) : NULL;
  int accept = (pan == sync_lb_target_pan);

  if(!accept && sync_lb_follow_valid && ts_addr != NULL
     && linkaddr_cmp(ts_addr, &sync_lb_follow_addr)) {
    accept = 1;
  }

  if(!accept) {
    sync_lb_rejected_ebs++;
    tsch_disassociate();
    return;
  }

  sync_lb_target_pan = pan;
  sync_lb_follow_valid = 0;
  notify(SYNC_LB_EV_JOINED);
  tsch_rpl_callback_joining_network();
}
/*---------------------------------------------------------------------------*/
void
sync_lb_tsch_leaving_network(void)
{
  tsch_rpl_callback_leaving_network();
  if(!tsch_is_coordinator) {
    notify(SYNC_LB_EV_LEFT);
  }
}
/*---------------------------------------------------------------------------*/
