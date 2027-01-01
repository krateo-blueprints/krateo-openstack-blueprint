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
  while Horizon's sign-out receiver is on, in every logout mode; otherwise it gives no address. Only the platform may set it.
- Where no descriptor is published, the new ConfigMap `<release>-descriptor-not-published` says why, as `NOTES.txt` does, and names
  the setting whose address is a placeholder.
- A host under `example.com` counts as not set wherever it comes from, `publicEndpoints.baseDomain`, `console.url` and the
  contract's `sloUrl` included: it is never published.
- The same rule now holds for `publicEndpoints`: its logout address is published only while Horizon's sign-out receiver
  (`componentValues.horizon.conf.horizon.backchannel_logout.enabled`) is on. An installation with `publicEndpoints` and the
  receiver off publishes no descriptor after the update until the receiver is on or the contract names an address.
- `console: null` is an empty console and passes; over a `console.horizonUrl` of the platform it is a removal, and refused.
- `console.url`, `publicEndpoints`, Horizon's sign-out receiver and the component list stay open and still decide the
  descriptor while the contract holds the chart's placeholder addresses. A platform whose addresses must not move sets both
  in `blueprintContract.sso`. README, "Fields that only the platform may set", lists what each field decides.
- Update `openstack-capabilities` to the blueprint's version first: an earlier one leaves the new fields open to everybody.
  Set `console.horizonUrl` and `accessEndLimitSeconds` once the older version of the kind is no longer served: a request
  through that version drops them.
- **Before updating:** if a chart or a person sets or changes one of these fields today, bind
  `openstack-privileged-fields` for them. README, "Fields that only the platform may set".
