---
type: Log
title: Glance, Cinder and Manila follow openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the three charts are merged with openstack-helm of 30 December 2026 and run the 2026.2 images. Meant for a new install;
  an update of an existing one is not tested.
- **To know when you order:**
  - `cinder-volume`, `manila-data`, `manila-scheduler` and `manila-share` are StatefulSets. The switches `manifests.deployment_volume`,
    `deployment_data`, `deployment_scheduler` and `deployment_share` are refused; use `manifests.statefulset_...`. The host names
    `cinder-volume-worker` and `manila-share-worker` stay.
  - Glance and Cinder refuse `manifests.certificates`: `tls.oslo_db` and `tls.oslo_messaging` switch TLS on per connection, with the
    client certificate in the Secret `secrets.tls.client.<service>`.
  - The Ingress objects and the image sync are gone. Use `publicEndpoints`.
  - Each `manila-share` backend can have its own StatefulSet: `pod.split_share_backends`.
- **Against upstream:** liveness of `cinder-api` asks a worker, not uwsgi's statistics port, which answers even with every worker stuck.
  The statistics listen on the loopback address. The APIs of Cinder and Manila have 4 threads, so one slow request does not hold up
  the rest. Upstream's waits for `User` and `Endpoint` objects of its own identity controller are left out, because that controller
  is not part of this blueprint.
- **As before:** Cinder needs a storage backend and Manila a share backend; without one the chart refuses to render and says what to set.
