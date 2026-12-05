---
type: Log
title: the redis chart runs the mirrored image, not Docker Hub's re-pushable tag
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **The redis chart now runs `ghcr.io/krateo-blueprints/images/redis:7.2.17-20261124`** (the server and the helm-test image), the
  copy #502 added to `hack/image-mirror.yaml`: `redis:7.2.17@sha256:8ee762cf…`, byte for byte, under a dated tag that is never
  moved. `docker.io/library/redis:7.2.17` was re-pushed on 2026-11-24 (image-scan run 46473352964), and the chart referenced it by
  tag with `IfNotPresent`, so an install or a rescheduled pod could pull bytes nobody had scanned.
  - **Same bytes as the tag served at the time:** the same 89 packages and the same CVEs as the previous digest, on amd64 and arm64
    (#502).
- **The inventory records the mirror, not the upstream tag.** `hack/images.yaml` and `docs/images.md` were regenerated with
  `gen-image-inventory.py --write --resolve`: the mirror serves `sha256:8ee762cf…` anonymously, and no other image's digest moved (the
  61 `observed` dates are the only other change). `hack/image-sources.yaml` names `image-mirror.yaml` beside `image-build.yaml` as a
  publisher of `ghcr.io/krateo-blueprints/images/`.
- **The CVE exception moved with the image.** zlib1g CVE-2023-45853 (`will_not_fix`) is re-keyed to the mirror reference, with the
  same expiry, 2027-02-15.
- **Releases:** this changes a chart image, so it ships with 0.3.76.
