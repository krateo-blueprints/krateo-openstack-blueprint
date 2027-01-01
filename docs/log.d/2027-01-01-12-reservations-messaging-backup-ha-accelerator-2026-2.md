---
type: Log
title: Blazar, Zaqar, Freezer, Cyborg and Masakari follow openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the five charts are taken from openstack-helm `b664a483f` and run OpenStack 2026.2. Masakari's API, engine and database
  job use this project's own 2026.2 image. The other images are upstream's dated 2026.2 builds.
- **For platform users:** Ingress objects, the image copy job and the old AppArmor annotations are gone, as upstream removed them.
  The Cyborg conductor and the Masakari engine are StatefulSets. The Blazar API runs under uWSGI. The Masakari host monitor is a
  Deployment. Generated passwords, drop-in files and readiness probes work as before.
- **Scope:** new installations only. An update from 0.3.x has not been tried and is not claimed.
