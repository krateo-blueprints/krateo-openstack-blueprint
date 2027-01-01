---
type: Log
title: Our own masakari, ceilometer, barbican and gnocchi images for OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** `hack/image-build.yaml` builds masakari, ceilometer, barbican and the four gnocchi images for OpenStack 2026.2, under tags
  dated 20270101. No chart uses them yet: each moves with its chart (#648).
- **Why they are still needed:** upstream's 2026.2 builds of 2026-12-28 lack `cryptography` in masakari (#463) and the Python
  `libvirt` module in ceilometer (#564), and barbican carries the Python and C headers of a build (#454). gnocchi is Kolla's 2026.2 build,
  on Ubuntu 24.04, minus its compiler packages.
- **cloudkitty is not built again:** upstream's 2026.2 image has `cryptography`, so the chart can go back to it.
- **New checks before an image is published:** each build runs its main programs as the user the chart gives them, on a read-only
  root file system (`start` in `hack/image-build.yaml`), and a pull request prints Trivy's CRITICAL and HIGH counts beside those of the
  image it replaces (`hack/scan-image-build.py`).
- **keystone-oidc** for 2026.2 is built in its own repository, krateo-blueprints/keystone-oidc.
