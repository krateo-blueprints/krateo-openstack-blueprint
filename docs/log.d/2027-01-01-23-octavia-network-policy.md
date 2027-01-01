---
type: Log
title: Octavia renders with network policies
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Fixed:** the Octavia chart did not render with `manifests.network_policy: true`. With the switch on, only the API's port
  (9876) is opened, to every source. The health manager, the worker and housekeeping run on their node's network, which a
  NetworkPolicy does not cover.
