---
type: Log
title: redis 7.2.17 is mirrored at the digest the tag now serves
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Docker Hub re-pushed `redis:7.2.17`.** The scheduled image-scan (run 46473352964, 2026-11-30) failed its `inventory` job: the
  tag serves `sha256:8ee762cf…`, not the recorded `sha256:5b816bb3…`. The chart references the image by tag with
  `IfNotPresent`, so a fresh install or a rescheduled pod would have pulled the new bytes unseen.
  - **Measured:** the new build is the official image rebuilt on 2026-11-24 from a newer docker-library-redis commit on a refreshed
    `bookworm-slim`. Trivy 0.76.1 with the workflow's flags, both digests, amd64 and arm64: the same 89 packages at the same versions,
    the same 1 CRITICAL (zlib1g CVE-2023-45853, allowlisted) and 38 HIGH, no CVE appearing or disappearing.
- **This change is the first half of the repo's rule for it** ("mirror any Docker Hub image whose recorded digest moves under a
  version tag", docs/supply-chain.md): `hack/image-mirror.yaml` copies `redis:7.2.17@sha256:8ee762cf…` to
  `ghcr.io/krateo-blueprints/images/redis:7.2.17-20261124` (the build date, never moved), and the recorded digest in
  `hack/images.yaml` is set to the one mirrored, which `image-mirror.py --check` requires.
- **The chart still runs the Docker Hub tag.** `image-mirror.py --apply` runs on push to main; only then does the mirror exist, and the
  inventory cannot record an image that does not yet pull anonymously. Pointing the chart at the mirror is the second half.
