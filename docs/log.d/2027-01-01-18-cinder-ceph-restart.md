---
type: Log
title: cinder-backup restarts when its Ceph key changes
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **cinder-backup restarts when its Ceph key changes.** With `krateo.ceph` references, cinder-backup mounts the same
  keyring as cinder-volume and now carries the same checksum of it, so it no longer keeps the old key after a rotation.
