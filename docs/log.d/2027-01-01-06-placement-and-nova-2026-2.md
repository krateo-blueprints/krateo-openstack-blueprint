---
type: Log
title: Placement and Nova move to openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Placement and Nova** stand on openstack-helm b664a483f and run the 2026.2 images (Ubuntu 26.04, Python 3.14). Nova's API,
  metadata, scheduler, conductor and compute services run on native threads, nova's new default; the console proxies stay on eventlet,
  which nova still recommends for them.
- **Changed names in Nova's configuration.** `endpoints.oslo_db` is the API database now and `endpoints.oslo_db_cell1` the main
  one, as upstream has them; the databases are called `nova`, `nova_cell0` and `nova_cell1`. `endpoints.oslo_db_api` is refused
  with that explanation.
- **Scheduler and conductor are StatefulSets.** They register under their pod's name, which stays the same when the pod is
  replaced, so the service list no longer fills with names that are down.
- **Stopping** a Nova service may take up to 180 s, so that running work can finish.
- **One database account.** The three databases log in as one MariaDB account, and the three addresses come from one Secret.
  Upstream spreads them over several, which could set two passwords for that account side by side.
- **uWSGI** serves four requests at a time in both charts, and its statistics listen on loopback. Liveness asks the API port
  (#110), readiness of Nova's two APIs asks `/healthcheck`. Placement's worker starts again when all its threads are stuck for
  60 s. Nova has no such limit, because a request that waits for a compute node may take minutes.
- **Refused instead of ignored:** `manifests.certificates`, which upstream replaced by `tls.oslo_db`, `tls.oslo_messaging` and
  `secrets.tls.ca`.
- **Gone with upstream:** the Ingress switches and the job that copied images. Services are exposed by `publicEndpoints`.
- **Not taken from upstream:** the custom resources for databases, message queues and identities; the jobs and the generated
  credentials stay (#228, #309).
