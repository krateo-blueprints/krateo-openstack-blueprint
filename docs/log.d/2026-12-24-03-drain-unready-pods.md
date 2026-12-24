---
type: Log
title: A node with unready pods can be drained
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** a node drain waited for ever on a pod that was never ready: its PodDisruptionBudget refused the eviction
  ([#415](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/415)).
- **Now:** every budget sets `unhealthyPodEvictionPolicy: AlwaysAllow`. An unready pod can always be evicted, ready ones stay
  guarded. `hack/validate-api-availability.py` requires it.
- **Also:** the `helm test` pods of keystone, manila, mistral, redis, swift and watcher take the umbrella's tolerations like every
  other pod ([#542](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/542)). `hack/validate-tolerations.py` now checks these pods too.
- **Upgrading:** no pod restarts because of this.
