---
type: Log
title: image_repo_sync names a maintained Docker image
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** the image scan failed on every release and pull request since 0.3.78, on `quay.io/airshipit/docker:27.5.0`.
- **Why:** 8 charts named that image and 23 named `docker.io/docker:17.07.0`, both past their end of support. Only the
  `image_repo_sync` Job uses them, which no default installation runs.
- **Now:** all 31 charts name `docker.io/docker:29.10.2-cli`, Docker's own image with the client alone, and the 9 exceptions for the old image are gone (#331).
