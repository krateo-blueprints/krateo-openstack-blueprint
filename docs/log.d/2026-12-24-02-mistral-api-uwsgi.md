---
type: Log
title: Mistral's API runs in uWSGI
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** one of two `mistral-api` pods was Ready and answered `GET /`, but no request that reads the database
  ([#573](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/573)).
- **Why:** `mistral-server` builds the application and forks afterwards. The application's cron trigger thread queries the
  database at once. When that query was still open at the fork, the serving process inherited the lock around database
  transactions, which nobody releases. Shown on a machine with a slow database: every request thread waited there.
- **Now:** uWSGI serves the API, as Mistral suggests at its start, and builds the application in each worker, after the fork.
  `conf.mistral.api.api_workers` sets the number of workers again, 4 by default; `mistral-server` ignored it.
- **Upgrading:** the `mistral-api` pods are replaced one after the other.
