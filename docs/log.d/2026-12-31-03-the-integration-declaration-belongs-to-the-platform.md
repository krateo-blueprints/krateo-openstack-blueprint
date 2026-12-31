---
type: Log
title: The integration declaration belongs to the platform
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Now:** `blueprintContract` of an `Openstack` object joins the fields that only the platform may set, as a whole.
  `ticketing.category`, `ticketing.subcategory` and `ticketing.routing.defaultPriority` stay open to everybody who may
  order. A field a later version adds is the platform's until it is listed as open.
- Removing a field of it counts as a change. An order that carries values the platform set can still be changed
  everywhere else.
- An order may set one section of `blueprintContract` alone, for example `ticketing`. The schema asked for all sections
  before; the chart's values hold the others. A section emptied by the values gives no descriptor.
- **New:** `console.horizonUrl`, Horizon's public address (`https://<host>`). The descriptor's logout address is then
  `<horizonUrl>/auth/backchannel-logout/`, below an address set in `blueprintContract` and above `publicEndpoints`, and only
  while Horizon's sign-out receiver is on; otherwise no descriptor is published and `NOTES.txt` says why. Only the platform
  may set it.
- The same rule now holds for `publicEndpoints`: its logout address is published only while Horizon's sign-out receiver
  (`componentValues.horizon.conf.horizon.backchannel_logout.enabled`) is on. An installation with `publicEndpoints` and the
  receiver off publishes no descriptor after the update until the receiver is on or the contract names an address.
- An order that sends `console: null` without the right is refused; leave the key out.
- **Before updating:** if a chart or a person sets or changes one of these fields today, bind
  `openstack-privileged-fields` for them. README, "Fields that only the platform may set".
