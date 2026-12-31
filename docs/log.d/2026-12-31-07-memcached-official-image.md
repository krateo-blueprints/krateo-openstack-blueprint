---
type: Log
title: memcached runs the Docker Official Image, 1.6.47
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the memcached chart ran `quay.io/airshipit/memcached:1.6.32` (memcached of October 2024 on Debian 12, linux/amd64
  only), which OpenStack-Helm still names at b664a483. A Trivy 0.76.1 scan on 2026-12-31 found 7 CRITICAL and 63 HIGH.
- **Now:** `docker.io/library/memcached:1.6.47-alpine3.25`: 0 CRITICAL and 3 HIGH in the same scan (the Debian 13 build of
  1.6.47 has 53 HIGH), so the 7 allowlist entries are gone. Same user id (11211), entrypoint and SASL and TLS options;
  also built for arm64 and others. The
  chart's script, probes and security settings are unchanged. The toleration for `node-role.kubernetes.io/master` is
  dropped, as upstream did.
- **To act on:** an order that sets `images.tags.memcached` to the old repository is refused, unless the platform allows
  that registry (README, fields that only the platform may set).
