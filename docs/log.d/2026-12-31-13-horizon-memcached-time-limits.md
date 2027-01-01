---
type: Log
title: Horizon's memcached client has time limits
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Horizon's memcached client has time limits.** `CACHES` had no `OPTIONS`, so a call to memcached waited as long as
  the kernel did, and requests could stay unanswered for minutes. Three new values,
  `conf.horizon.local_settings.config.cache_connect_timeout` (default 2 s) and `cache_timeout` (default 3 s), above 0,
  fractions allowed, and `cache_dead_timeout` (default 5 s instead of pymemcache's 60 s): how long after leaving
  memcached out a worker tries it again. They are written only when `cache_backend` is Django's `PyMemcacheCache`. A request that runs into
  a limit now answers with an error; reading memcached as empty instead (`ignore_exc`) is not set.
