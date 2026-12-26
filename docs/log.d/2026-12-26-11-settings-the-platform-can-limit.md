---
type: Log
title: Settings the platform can limit
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Settings the platform can limit.** `openstack-capabilities` has a new option, off by default. When it is on, users
  without the additional right can set or change only the released fields of an `Openstack` object. The option is
  `orderLimits`; the right is `update` on `ordersettings.approvals.openstack.krateo.io`, carried by the ClusterRole
  `openstack-order-settings`. An empty value counts as not set. README, "Settings the platform can limit".
