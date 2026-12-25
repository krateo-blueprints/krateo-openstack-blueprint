---
type: Log
title: Horizon is no longer on NodePort 31000 by default
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** Horizon's Service took NodePort 31000. On a cluster where another Service holds that port, such as Krateo's portal
  with its default settings, Horizon's first install failed again and again (`provided port is already allocated`).
- **Now:** `componentValues.horizon.network.dashboard.service.type` is `ClusterIP` by default. The dashboard is then also no longer
  served over plain HTTP on every node. `kubectl -n openstack port-forward svc/horizon-int 8080:80` opens it.
- **Upgrading:** if you open Horizon on port 31000 of a node, set `type: NodePort` before you upgrade; the port goes away
  otherwise. A `type` you have set, and an install with `publicEndpoints`, stay as they are.
