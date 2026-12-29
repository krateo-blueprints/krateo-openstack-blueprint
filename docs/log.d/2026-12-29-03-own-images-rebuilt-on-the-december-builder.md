---
type: Log
title: Our own masakari, cloudkitty, ceilometer and barbican images are rebuilt on the 2026-12-28 builder
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** the images this repository builds used upstream's 2026-11-17 builder, whose constraints had
  keystonemiddleware 12.1.0 (the masakari and cloudkitty build logs show `keystonemiddleware==12.1.0`); barbican is
  upstream's 2026-11-17 build minus its compiler packages. OSSA-2026-052 affects keystonemiddleware before 12.1.1 (#617).
- **Now:** `hack/image-build.yaml` adds a rebuild of each on upstream's 2026-12-28 venv_builder and base (constraints of
  2026-12-17, keystonemiddleware 12.1.1) and openstack-helm-images d8547521, at the same source commits; barbican is
  upstream's 2026-12-28 build minus the same packages. The targets are dated 20261229. The charts move to them in a
  change of their own, which also removes the entries they supersede.
- **Also:** `hack/image-build.py --check` accepts an entry whose target is a new build of a repository the charts already
  run (a rebuild waiting for its publish), with self-test cases for it. gnocchi waits for a measurement of Kolla's
  current build.
