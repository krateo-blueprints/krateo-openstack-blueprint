---
type: Log
title: publicEndpoints routes the console proxy that nova runs, and Skyline on request
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** `publicEndpoints` routed the noVNC proxy whatever `console.console_kind` was, so with `spice` or `serial` the
  route led to a Service that did not exist, and the console in use had no route. Skyline had none either (#327).
- **Now:** the route follows `console_kind`, with nova's public URL to match, and only while that proxy is deployed. A
  selected Skyline is routed at `skyline.<baseDomain>` only with `publicEndpoints.skyline.enabled: true`, so an upgrade
  makes nothing of Skyline public.
- **Also:** the serial proxy's Service selected no pod, and now does. With `publicEndpoints` on, the spice proxy leaves the
  host network.
- With `publicEndpoints` off, the orchestrator renders as before. Not run on a cluster.
