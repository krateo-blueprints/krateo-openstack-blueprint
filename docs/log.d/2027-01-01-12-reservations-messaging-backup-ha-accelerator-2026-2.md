---
type: Log
title: Blazar, Zaqar, Freezer, Cyborg and Masakari follow openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the five charts are taken from openstack-helm `b664a483f` and run OpenStack 2026.2. Masakari's API, engine and database
  job use this project's own 2026.2 image. The other images are upstream's dated 2026.2 builds. Blazar's chart is kept up to
  date, but Blazar is not part of this release.
- **For users of the services:**
  - **Freezer: backups, jobs, sessions, actions and clients belong to the project, no longer to the person who made them.** Whoever
    has the `reader` role in the project sees them all, and whoever has `member` can also change and delete them. Freezer 2026.2 has
    no setting that brings the narrower view back: its policy rules see the project, not the owner. They can only take the access
    away from a role as a whole. To keep backups apart, use separate projects.
  - Freezer's API v1 and Zaqar's API v1.1 are gone; use v2 of both.
  - Cyborg: accelerator requests belong to a project, and one that is bound to a server can be changed only with a service token, as
    Nova sends it.
- **For platform users:** Ingress objects, the image copy job and the old AppArmor annotations are gone, as upstream removed them,
  and the form no longer offers their switches. The Cyborg conductor and the Masakari engine are StatefulSets
  (`manifests.statefulset_conductor`, `manifests.statefulset_engine`); the chart refuses the old names.
  Generated passwords and drop-in files are kept.
  - The Keystone account for the test pod gets its Secret only together with that pod (`manifests.pod_rally_test`, Blazar and
    Zaqar); Masakari has no test pod and no longer has the Secret. Zaqar's `pod_rally_test` had no effect before; it now
    switches the pod on.
  - The Blazar API runs under uWSGI, and its tables are created by the database job, no longer by the manager. Its probes send a
    request without a token through a worker and accept only the refusal, 401.
  - Blazar and Cyborg API: four requests at a time per process; uWSGI's statistics are reachable only inside the container; a worker
    with all threads stuck starts again after 180 seconds. Both restart only after five minutes without an answer.
  - The Masakari host monitor (`manifests.host_monitor`, off by default) is a Deployment and asks Kubernetes which nodes are Ready,
    instead of Pacemaker. Switched on, its service account may list the nodes of the whole cluster, and the chart creates that right
    only then. It watches the nodes labelled `openstack-compute-node=enabled`, and Nova's host names must be the node names.
- **Scope:** new installations only. An update from 0.3.x has not been tried and is not claimed.
