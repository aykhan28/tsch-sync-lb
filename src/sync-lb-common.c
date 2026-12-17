/*
 * tsch-sync-lb: run-time PAN filter, schedule helpers and shared utilities.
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
void
sync_lb_lladdr_of_id(uint16_t id, linkaddr_t *addr)
{
  int i;
  /* Same layout as arch/platform/cooja/platform.c */
  for(i = 0; i < LINKADDR_SIZE; i += 2) {
    addr->u8[i] = id >> 8;
    addr->u8[i + 1] = id & 0xff;
  }
}
/*---------------------------------------------------------------------------*/
void
sync_lb_ipaddr_of_id(uint16_t id, uint16_t prefix, uip_ipaddr_t *addr)
{
  /* IID = lladdr with the U/L bit flipped */
  uip_ip6addr(addr, prefix, 0, 0, 0, 0x0200 ^ id, id, id, id);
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
uint16_t
sync_lb_shared_choff(uint8_t net)
{
#if SYNC_LB_PARTITION
  return net == 2 ? 1 : 0;
#else
  (void)net;
  return 0;
#endif
}
/*---------------------------------------------------------------------------*/
void
sync_lb_apply_shared_cell(uint8_t net)
{
#if SYNC_LB_PARTITION
  struct tsch_slotframe *sf = tsch_schedule_get_slotframe_by_handle(0);
  uint16_t ch = sync_lb_shared_choff(net);

  if(sf == NULL || tsch_schedule_get_link_by_offsets(sf, 0, ch) != NULL) {
    return;
  }
  tsch_schedule_remove_link_by_offsets(sf, 0, 0);
  tsch_schedule_remove_link_by_offsets(sf, 0, 1);
  tsch_schedule_add_link(sf,
      LINK_OPTION_RX | LINK_OPTION_TX | LINK_OPTION_SHARED | LINK_OPTION_TIME_KEEPING,
      LINK_TYPE_ADVERTISING, &tsch_broadcast_address, 0, ch, 1);
#else
  (void)net;
#endif
}
/*---------------------------------------------------------------------------*/
int
sync_lb_add_dedicated_link(uint8_t options, uint16_t peer, uint16_t ts, uint16_t ch)
{
  struct tsch_slotframe *sf;
  linkaddr_t addr;
  uint8_t opt = 0;

  sf = tsch_schedule_get_slotframe_by_handle(SYNC_LB_DEDICATED_SF_HANDLE);
  if(sf == NULL) {
    sf = tsch_schedule_add_slotframe(SYNC_LB_DEDICATED_SF_HANDLE, SYNC_LB_SLOTFRAME_LEN);
  }
  if(sf == NULL) {
    return 0;
  }
  sync_lb_lladdr_of_id(peer, &addr);
  if(options & 1) {
    opt |= LINK_OPTION_TX;
    tsch_queue_add_nbr(&addr);
  }
  if(options & 2) {
    opt |= LINK_OPTION_RX;
  }
  return tsch_schedule_add_link(sf, opt, LINK_TYPE_NORMAL, &addr, ts, ch, 1) != NULL;
}
/*---------------------------------------------------------------------------*/
int
sync_lb_remove_dedicated_link(uint16_t ts, uint16_t ch)
{
  struct tsch_slotframe *sf = tsch_schedule_get_slotframe_by_handle(SYNC_LB_DEDICATED_SF_HANDLE);
  return sf != NULL && tsch_schedule_remove_link_by_offsets(sf, ts, ch);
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
  /* Use the shared cell of the joined network's partition */
  sync_lb_apply_shared_cell(sync_lb_net_of_pan(pan));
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
