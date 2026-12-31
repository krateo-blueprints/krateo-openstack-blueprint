---
type: Log
title: Check a cluster's orders against a release before updating
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Check a cluster's orders against a release before updating.** `hack/check-orders-render.sh` renders every
  `Openstack` order of the namespaces you name with a release's charts, in a Job on that cluster, and writes per order
  and component whether it renders, which fields are refused, or that it was not measured. No value of an order is
  shown. "Renders" does not mean the update goes through; `hack/check-orders-render/README.md` says what is not covered
  and which limits are still open.
