---
type: Log
title: cinder-backup reads the projected ceph.conf; Trove's network policy renders
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Backups with a Ceph storage backend:** with `storage.backend` `ceph-rook` or `ceph-external`, `cinder-backup` now mounts the
  Secret `cinder-ceph-etc`, as `cinder-volume` does. Before, its pod waited for a ConfigMap `ceph-etc` that nothing writes.
- **Trove:** `manifests.network_policy` renders now, with the same template as the other charts. As delivered, the policy
  allows everything; the rules are in `network_policy.trove`.
- **Backups into Ceph** (`backup_driver` Ceph) are refused at render with a ceph `storage.backend`: nothing writes a key for the
  backup user there. The default Swift driver and the POSIX driver work.
- **Cyborg and Placement:** with `manifests.network_policy` the policy now opens the API port. Before, it let nothing in.
