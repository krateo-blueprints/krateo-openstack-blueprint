---
type: Log
title: "memcached: the official 1.6.45 image"
description: "memcached moves from airshipit's 1.6.32 image to the official Docker image."
---
- **memcached runs `docker.io/library/memcached:1.6.45` (#333).** `quay.io/airshipit/memcached:1.6.32` had 7 CRITICAL findings
  and airshipit publishes no newer tag; the candidate scan of the official image found none. The start script, the user
  (uid 65534) and the probes are unchanged.
- **Upgrading:** memcached restarts, so the token cache starts empty.
