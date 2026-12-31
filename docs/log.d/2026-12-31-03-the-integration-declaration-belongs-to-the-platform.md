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
- An order may set one section of `blueprintContract` alone, and one field of its `sso` or `sso.logout`, for example only
  `sso.logout.backchannelLogoutUrl`. The schema asked for all sections before; the chart's values hold the others.
- **Before updating:** if a chart or a person sets or changes one of these fields today, bind
  `openstack-privileged-fields` for them. README, "Fields that only the platform may set".
