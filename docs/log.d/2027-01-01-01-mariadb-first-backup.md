---
type: Log
title: MariaDB backups no longer stop a fresh install
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Was:** with `manifests.cron_job_mariadb_backup` and `manifests.pvc_backup` on, the backup claim had no user until the
  first scheduled run. On a `WaitForFirstConsumer` StorageClass it stayed `Pending` and the install stopped after the first
  tier ([#640](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/640)).
- **Now:** a `mariadb-first-backup` Job takes one backup as soon as the database answers, which also binds the claim. It
  creates the database `krateo_backup_check` (one row) so that there is something to back up on an empty server, and does
  nothing once a verified archive is in the volume.
- **Refused:** `manifests.cron_job_mariadb_backup: true` without `conf.backup.enabled: true`. Its scripts are only there
  with it, so every run failed.
- With backups off (the default), nothing changes.
