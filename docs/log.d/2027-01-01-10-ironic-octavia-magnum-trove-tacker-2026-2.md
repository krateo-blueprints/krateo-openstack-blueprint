---
type: Log
title: Bare metal, load balancers, container clusters, databases and network functions move to 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Charts:** Ironic, Octavia, Magnum, Trove and Tacker now follow openstack-helm master (b664a483f) with the OpenStack 2026.2
  images. Fresh installs only: updating an installed 0.3.x is not tested.
- **Magnum:** with OpenStack 2026.2 Magnum has no cluster driver built in, so no cluster can be created with the default image.
  Magnum removed its Heat driver, and the Cluster API driver is a separate package the image does not contain. The API answers.
  So Magnum is not part of this release and cannot be ordered; it returns once it has created a cluster in a test. In the
  chart the driver's settings are in `conf.magnum.capi_helm`, the name that driver reads, and `[keystone_auth]` is set.
- **Ironic:** the API runs under uWSGI (four requests at a time, statistics on loopback). The cleaning network is configured by
  name. Real servers need `conf.ironic.service_catalog.endpoint_override`, an address of the Ironic API they can reach: without it
  the conductor warns, and an address that resolves only inside the cluster is refused. The deploy agent's image is the 2026.2 one.
  The optional console proxy gets the generated credentials. The conductor no longer mounts the host's `/dev`, `/sys` and `/var/run` and no longer shares the host's IPC namespace.
  The database sync also runs the online data migrations. `network.pxe.neutron_subnet_dns_nameserver` still has no default.
- **Octavia:** the driver agent runs beside the API in the same pod and has no Deployment of its own. The test user's Secret
  is rendered only with `manifests.pod_rally_test`.
  `manifests.deployment_driver_agent`, `manifests.secret_db_persistence` and `manifests.secret_credential_keys` are gone.
  The job board is off, as in Octavia itself: it needs a server this platform does not install, and by Octavia's source no request finishes without it.
  The README says what a load balancer that carries traffic needs besides; the worker's log names what is missing.
- **Trove:** the database purge job is gone; Trove 2026.2 has no such command. `manifests.job_bootstrap` is no longer offered; it did nothing.
- **Tacker:** the conductor is a StatefulSet (`manifests.statefulset_conductor`; the old name is refused). The conductor fetches one fixed version of helm
  (3.22.2) and installs it only when the checksum is right. Without internet access it starts without helm and says so. The server
  no longer fetches it.
- **Not taken from upstream:** the resources of its identity controller, which is not part of this platform.
