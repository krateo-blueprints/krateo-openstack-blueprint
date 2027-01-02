---
type: Log
title: An order on kept data takes up its external networks again
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Fixed:** an order that was removed and ordered again on the kept database never became Ready when it had
  `external.networks`. Removing it asked Neutron to delete the networks. One in use could not be deleted, and its resource,
  still in deletion, blocked the next order; an unused one was lost.
- The `NeutronNetwork` and `NeutronSubnet` resources now stay when the order is removed, as the database does, and the next
  order takes them over: same network, same ids, same floating addresses. A network of the same name that somebody else made is
  never taken over.
- Taking a network out of `external.networks` still deletes it, and it now works for the last one too: what the controller
  needs for the deletion stays until it is done. README, "External networks".
