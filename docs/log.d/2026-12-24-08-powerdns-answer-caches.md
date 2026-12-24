---
type: Log
title: a new DNS record no longer stays PENDING for ten minutes
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** in the complete test of 0.3.82 a new record was still PENDING in Designate after 300 seconds, although
  both PowerDNS replicas already served it.
- **Why:** each replica answers from its own caches for up to 20 seconds. After a change Designate's producer hands the worker
  the zone with its old serial, so one cached answer counts as "done"; the central service then waits for the new serial.
  Designate's recovery sent the change again after about 10 minutes. Designate's own fix (bug 2171837) is on its master branch
  since 2026-12-14 and not in 2026.1.
- **Now:** PowerDNS answers from the database (`cache-ttl`, `query-cache-ttl`, `negquery-cache-ttl` and
  `zone-cache-refresh-interval` are 0 in `conf.pdns`). Measured on one installation: 8 of 31 records stuck with the caches on,
  0 of 42 with them off, and a new record is ACTIVE after 10 seconds (median) instead of 23.
- **The guard:** `hack/smoke-powerdns.py` writes to the database as another replica would and requires the new answer at once.
