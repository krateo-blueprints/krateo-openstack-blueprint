---
type: Log
title: Placement and Nova move to openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Placement and Nova** stand on openstack-helm b664a483f and run the 2026.2 images (Ubuntu 26.04, Python 3.14). Nova's API,
  metadata, scheduler, conductor and compute services run on native threads, nova's new default; the console proxies stay on eventlet,
  which nova still recommends for them.
- **`endpoints.oslo_db` of Nova means another database now.** An order that sets these fields has to be changed by hand, because
  `oslo_db` is still accepted and would silently point at the other one. API database: `endpoints.oslo_db`, called `nova` by default
  (before: `endpoints.oslo_db_api`, `nova_api`). Main database, with the machines: `endpoints.oslo_db_cell1`, `nova_cell1` (before:
  `endpoints.oslo_db`, `nova`). cell0 stays `endpoints.oslo_db_cell0`, `nova_cell0`.
  `endpoints.oslo_db_api` is refused with that explanation. The umbrella gives all three the same generated password, and an order
  for Nova alone has to set `passwordFrom` on all three or on none.
  Two of the three that name the same database on the same server are refused.
  **Never point 0.4.0 at an existing nova database of 0.3.x:** what was the main database there would be used as the API database.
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
- **TLS to the database or RabbitMQ** needs `endpoints.oslo_db.host_fqdn_override.default.tls` with an `issuerRef`, and for
  RabbitMQ also `endpoints.oslo_messaging.port.https`. The charts say so when one is missing.
- **Nova's test user** gets its Secret only together with the test pod (`manifests.pod_rally_test`), the only thing that reads it.
- **Gone with upstream:** the Ingress switches and the job that copied images. Services are exposed by `publicEndpoints`.
- **Not taken from upstream:** the custom resources for databases, message queues and identities; the jobs and the generated
  credentials stay (#228, #309).
