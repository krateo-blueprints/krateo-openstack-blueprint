---
type: Log
title: Swift, Designate and PowerDNS move to openstack-helm master, OpenStack 2026.2 and PowerDNS 5.1
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the `swift` and `designate` charts follow openstack-helm `b664a483f` and run OpenStack 2026.2; `powerdns` follows the
  same commit and runs PowerDNS Authoritative 5.1.8.
- **For somebody who uses the platform:** Designate's central, producer and worker are StatefulSets with headless Services
  (`manifests.statefulset_*` replaces `manifests.deployment_*`). Its programs run as uid 42424 with a read-only root file system
  and a writable `/tmp`, and its API runs under uWSGI with threads. PowerDNS's configuration is a Secret instead of a ConfigMap.
  The charts have no Ingress templates and no image sync job any more. Swift still needs
  `ring.shared_storage.storageClassName`, a class that gives ReadWriteMany; without it the chart refuses to render.
- **Swift's hash path prefix and suffix are secrets of each installation:** they decide where every object is stored and can
  never change once something is stored. The chart had published defaults for them, in a ConfigMap. Now the order generates both,
  Swift reads them from the Secret `swift-conf`, and the chart refuses to render without them or with a published placeholder.
  Each storage device keeps a fingerprint of the values it was written with, and Swift does not start on one that holds data and
  whose fingerprint does not match. A device without data gets a new fingerprint, once all devices of the pod passed the check.
- **Designate's unused test user is gone:** the chart has no test pod, so it no longer asks for a password for one.
- **Kept:** generated passwords, the jobs that create databases, queues and registrations, and PowerDNS's own schema job.
- **Fresh installs only:** an update from 0.3.x is not tested.
