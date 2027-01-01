---
type: Log
title: Bare metal, load balancers, container clusters, databases and network functions move to 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Charts:** Ironic, Octavia, Magnum, Trove and Tacker now follow openstack-helm master (b664a483f) with the OpenStack 2026.2
  images. Fresh installs only: updating an installed 0.3.x is not tested.
- **Magnum:** with OpenStack 2026.2 Magnum has no cluster driver built in, so no cluster can be created with the default image.
  Magnum removed its Heat driver, and the Cluster API driver is a separate package the image does not contain. The API answers.
  An image with a driver goes in `images.tags.magnum_api` and `magnum_conductor`, its settings in `conf.magnum.<section>`
  (the default section is now `capi_helm`, the name that driver reads). The chart also sets `[keystone_auth]`.
- **Ironic:** the API runs under uWSGI (four requests at a time, statistics on loopback). The cleaning network is configured by
  name. The conductor no longer mounts the host's `/dev`, `/sys` and `/var/run` and no longer shares the host's IPC namespace.
  The database sync also runs the online data migrations. `network.pxe.neutron_subnet_dns_nameserver` still has no default.
- **Octavia:** the driver agent runs beside the API in the same pod and has no Deployment of its own. The test user's Secret
  is rendered only with `manifests.pod_rally_test`.
  `manifests.deployment_driver_agent` and `manifests.secret_db_persistence` are gone.
- **Trove:** the database purge job is gone; Trove 2026.2 has no such command.
- **Tacker:** the conductor is a StatefulSet (`manifests.statefulset_conductor`; the old name is refused).
- **Not taken from upstream:** the resources of its identity controller, which is not part of this platform.
