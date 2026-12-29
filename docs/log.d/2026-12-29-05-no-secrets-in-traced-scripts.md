---
type: Log
title: Chart scripts no longer print passwords and keys to their logs
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** helm-toolkit's ks-domain-user.sh runs under `set -x`, which prints each command with its arguments
  expanded, and passed the domain user's password on three command lines: heat's stack-domain user (on by default),
  and magnum's and gnocchi's, were in the Job's log on every install and upgrade. glance's storage-init.sh printed a
  token, the radosgw swift secret and the temp-URL key (swift and radosgw stores), and libvirt.sh the Ceph cinder key
  (Ceph storage). Found from upstream openstack-helm 7e6928dd9, which fixed one of the three domain-user lines (#617).
- **Now:** the password is no longer passed to `user create`, and every command carrying a secret runs with tracing
  off (`set +x` ... `set -x`), as ks-user.sh already did.
- **Also:** hack/validate-no-traced-secrets.py fails any chart script line that runs with tracing on and carries a
  secret argument or a variable named like one, with self-test cases. Logs already written by earlier Jobs still hold
  those values: rotating the affected passwords is the remedy for existing installs.
