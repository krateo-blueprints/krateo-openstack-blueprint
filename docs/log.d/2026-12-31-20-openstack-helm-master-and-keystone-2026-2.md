---
type: Log
title: The charts start moving to openstack-helm master and OpenStack 2026.2, Keystone first
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the vendored charts came from openstack-helm commits of April to June 2026, and none said from which. The re-vendor
  tool merged only values.yaml, against published chart versions, so every newer upstream template had to be carried by hand
  (#56, #621).
- **Now:** `hack/upstream-target.yaml` names the commit all charts move to (b664a483f, 2026-12-30) and the decisions that hold for
  all of them; `hack/upstream.d/<chart>.yaml` names the commit each chart stands on. `hack/revendor.py` merges templates with git
  and values key by key from these records, and `hack/validate-upstream-record.py` refuses a chart without one.
- **helm-toolkit** stands on the target. The helpers upstream removed (Ingress, image sync) stay until the last chart that calls
  them has moved; the gate names them when they can go.
- **Keystone** is the first chart, with the 2026.2 images (Ubuntu 26.04, Python 3.14). It runs under uWSGI, as upstream does now.
  Where `conf.wsgi_keystone` is set, as OIDC federation needs, it still runs under Apache.
- **Not taken from upstream:** its controllers for identities, databases and message queues, which watch custom resources in the
  whole cluster. The jobs and the generated credentials stay (#228, #309).
- **What an update costs:** the toolkit's init container has one more variable, so every pod of every chart is replaced once, also
  in charts that have not moved. Measured from 0.3.89 with MariaDB, Memcached, Keystone and Horizon: sign-in failed for 57 s while
  the single MariaDB server restarted. Keystone's own rollout caused no failure.
- **Measured:** projects, users, groups, roles, application credentials, EC2 credentials, tokens and signed-in Horizon sessions
  survive the update, a change to Apache and back, and the way back to 0.3.89. Keystone's database has the same schema in 2026.1
  and 2026.2.
- **Fixed: rotating the keys that encrypt stored credentials** (`manifests.cron_credential_rotate`, off by default). The Job
  reported success and rotated nothing, in 0.3.89 too: it had no Fernet keys, and the script ignored the error. Now a failed command
  fails the Job and leaves the Secret as it was, and every credential is moved to the current key before a rotation drops an old
  one. A second rotation within an hour is refused, and the rotation Jobs may read and write only their own Secret.
  `jobs.credential_rotate.min_interval` and `migrate_wait` must be whole numbers; anything else, also null, is refused.
  **Guard:** `validate-key-rotation`.
- **Federation** needs the image `keystone-oidc:2026.2-ubuntu_resolute-0.3.0`, which is published. `docs/configuration.md` names it
  with its digest. The chart now refuses a configuration for it that lacks Apache or the OIDC directives, and protects every
  federated sign-in address itself: the names of the claims are reserved for the sign-in module, in `wsgi.py`, whatever
  `conf.wsgi_script` says. The issuer and the claims are read from the module's own variables, `OIDC-iss` and the like, so an order or
  a mapping with `HTTP_OIDC_...` names has to change. **Guard:** `validate-keystone-oidc-secret`.
- **uWSGI** serves four requests at a time. When all four are stuck for 60 s the worker starts again; one stuck request beside
  healthy ones is not ended. Its statistics listen on loopback.
- **Refused instead of ignored:** `manifests.certificates`, which upstream replaced by `tls.oslo_db`, `tls.oslo_messaging` and
  `tls.identity`.
- **Only the platform may set** `identity.openrc`.
