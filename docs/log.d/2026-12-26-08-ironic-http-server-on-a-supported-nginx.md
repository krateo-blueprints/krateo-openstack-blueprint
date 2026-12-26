---
type: Log
title: "ironic: the HTTP boot server runs nginx 1.30.6"
description: "ironic's iPXE HTTP server moves from nginx 1.13.3, past end of support, to the official 1.30.6 image."
---
- **ironic's HTTP boot server runs `docker.io/library/nginx:1.30.6` (#329).** It ran `nginx:1.13.3` on Debian 9, past end
  of support, with 54 CRITICAL findings. The candidate scan of 1.30.6 found one (CVE-2026-6653, libxml2, no fixed version),
  which has its own allowlist entry. The chart's configuration and start script are unchanged. Not yet run on a bare-metal path.
