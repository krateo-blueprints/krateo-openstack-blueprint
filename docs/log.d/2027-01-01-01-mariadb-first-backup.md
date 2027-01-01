---
type: Log
title: MariaDB backups no longer stop an install, and a failed one is reported
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Was:** with `manifests.cron_job_mariadb_backup` and `manifests.pvc_backup` on, the backup claim had no user until the
  first scheduled run. On a `WaitForFirstConsumer` StorageClass it stayed `Pending` and the install stopped after the first
  tier ([#640](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/640)). And a dump that failed, or an archive
  that did not pass its check, ended as a successful Job.
- **Now:** the hook Job `mariadb-backup-setup` creates the claim outside the Helm release and starts the Job `mariadb-first-backup`.
  The install waits for neither, so a claim that cannot bind, a missing image or a slow backup does not stop it. The first backup
  creates the database `krateo_backup_check`, so that there is something to back up on an empty server.
- **A backup counts only with its `.passed` file.** Without one for the new archive the first and the scheduled Job fail. Unchecked
  archives of failed runs no longer pile up, and two backups at the same time wait for each other.
- **Changed:** the claim stays when the component is removed. Delete it by hand.
- **Backups of an earlier database stay:** the claim outlives the database, and old archives are deleted by age. A new database
  that finds archives of an earlier one renames their folder to `archive-before-<date>`. Nothing deletes it, and every run reports
  how much room it takes.
- **Refused:** `conf.backup.days_to_keep: 1`, which would delete the last checked backup before the new one is checked; and
  `manifests.cron_job_mariadb_backup: true` without `conf.backup.enabled: true`. Its scripts are only there with it, so every run
  failed. `manifests.cron_job_mariadb_backup: true` without `manifests.pvc_backup: true` is refused too: the archives would be
  spread over the nodes' own disks, and those of an earlier database could be deleted.
- **README:** how to look at the first backup, and how to restore one.
- With backups off (the default), nothing changes.
