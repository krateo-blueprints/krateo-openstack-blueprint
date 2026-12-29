---
type: Log
title: The four gnocchi images are rebuilt from Kolla's 2026-12-29 builds
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** our gnocchi images (Kolla's builds minus compile-time packages, 2026-11-24) carry keystonemiddleware
  12.1.0 (measured 2026-12-29 in gnocchi-api: `importlib.metadata`), which OSSA-2026-052 affects (#617).
- **Now:** `hack/image-build.yaml` rebuilds gnocchi-api, -metricd, -statsd and -base from Kolla's builds of 2026-12-29,
  pinned by digest (keystonemiddleware 12.1.1, gnocchi 4.7.0 measured in each), minus the same packages. The targets are
  dated 20261229; the charts move to them in the change that moves the rest of #617.
