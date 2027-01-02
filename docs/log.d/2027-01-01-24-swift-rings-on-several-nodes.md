---
type: Log
title: Swift works on a cluster with several nodes
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What was wrong:** the rings tell Swift's proxies where every object is. The proxies read them from `/etc/swift` of their own node,
  but only the storage node and the node of the builder Job had them, so a proxy on a third node never started. The Job also ran
  on any node and wrote that node's address into the rings, so the other proxies answered 503. Measured twice on three nodes. Both
  faults are upstream's, and with one node neither shows.
- **Now:** the proxies mount the shared volume that already held the rings, and the Job runs on the storage node. With
  `manifests.pvc: false` there is no shared volume, so the proxies run on the storage node too.
- **The Job runs again at every upgrade** and goes on from the rings that exist. Running pods see a new device without a restart.
  When the rings name another node, the Job stops and changes nothing: a second set of rings would lose every stored object.
- **One storage node:** `componentValues.swift.labels.storage` must match exactly one node. A second one looked healthy before and
  never got any data. Now its pod refuses to start and says why. README, "swift needs exactly one storage node".
- **The guard:** `hack/validate-swift-rings.py` runs both scripts against made-up nodes.
