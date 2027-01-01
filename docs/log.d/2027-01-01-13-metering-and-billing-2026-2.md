---
type: Log
title: Aodh, Ceilometer, Gnocchi, CloudKitty and Watcher move to openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Aodh, Ceilometer, Gnocchi, CloudKitty and Watcher** stand on openstack-helm b664a483f (2026-12-30) and take its images for
  OpenStack 2026.2. Their APIs run under uWSGI, CloudKitty's processor and Watcher's applier run as StatefulSets, and the
  configuration is a Secret. Updating these charts from 0.3.x is not tested.
- **uWSGI settings** as for Keystone: statistics on 127.0.0.1 only, four threads, and a worker with every thread stuck starts
  again. Aodh's API probe asks `/healthcheck`, so that it passes only when a worker answers.
- **Not taken from upstream:** the waits on its identity controller's custom resources and its database and message queue
  resources. The jobs and the generated credentials stay (#228, #309).
- **Ceilometer** takes upstream's meters and Gnocchi resource types, which now carry the metadata added here before, and also
  send capacity and load balancer, DNS zone and share metrics. Publishers stay `gnocchi://` only (#294).
