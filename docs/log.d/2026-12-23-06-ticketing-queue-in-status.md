---
type: Log
title: the composition's status names its help desk queue
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** a portal could not tell which team a request raised from an OpenStack composition belongs to. The queue was
  only in the blueprint's descriptor.
- **Now:** `status.ticketing.queue` carries it. It follows `blueprintContract.ticketing.routing.queue`, default `openstack-support`.
- **A gate.** `hack/validate-ticketing-queue.py` executes the expression with and without the setting, and fails when the default
  differs from the chart's.
- **Upgrading:** nothing to set, and no chart value changes.
