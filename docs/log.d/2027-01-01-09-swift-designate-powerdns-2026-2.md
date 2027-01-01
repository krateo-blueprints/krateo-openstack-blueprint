---
type: Log
title: Swift, Designate and PowerDNS move to openstack-helm master, OpenStack 2026.2 and PowerDNS 5.1
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the `swift` and `designate` charts follow openstack-helm `b664a483f` and run OpenStack 2026.2; `powerdns` follows the
  same commit and runs PowerDNS Authoritative 5.1.8.
- **For somebody who uses the platform:** Designate's central, producer and worker are StatefulSets with headless Services
  (`manifests.statefulset_*` replaces `manifests.deployment_*`), its configuration is a Secret, its API runs under uWSGI with
  threads. PowerDNS's configuration is a Secret. The charts have no Ingress templates and no image sync job any more. Swift
  still needs `ring.shared_storage.storageClassName`, a class that gives ReadWriteMany; without it the chart refuses to render.
- **Kept:** generated passwords, the jobs that create databases, queues and registrations, and PowerDNS's own schema job.
- **Fresh installs only:** an update from 0.3.x is not tested, and PowerDNS 5.1 brings its own database schema.
