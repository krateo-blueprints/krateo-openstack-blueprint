---
type: Log
title: mariadb-controller no longer restarts when the Kubernetes API is briefly away
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** one failed request to the Kubernetes API ended `mariadb-controller`, and Kubernetes started it again
  ([#563](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/563)). The database was not affected.
- **Now:** it logs one line and tries again 10 seconds later. After 10 failed passes in a row it exits, so a lasting failure stays
  visible. `pod.env.mariadb_controller.MARIADB_CONTROLLER_MAX_FAILED_PASSES` sets the number.
- **Changed default:** one request waits 10 seconds instead of 60 (`MARIADB_CONTROLLER_PYKUBE_REQUEST_TIMEOUT`).
- **Upgrading:** the controller's pod is replaced once. The database keeps running.
