---
type: Log
title: Heat, Mistral and Barbican run OpenStack 2026.2, and Barbican has new roles
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Barbican's roles change:** storing, reading and deleting secrets now takes the role `member` in the project, or `admin`. The old
  roles `creator`, `observer` and `audit` no longer give access, and a token must be for a project. Give users who had only an old role
  the role `member`. `reader` alone does not list or read secrets.
- **What:** the three charts follow openstack-helm of 2026-12-30 and use the 2026.2 images; Barbican's is our own build. Configuration
  files are Secrets now, heat-engine is a StatefulSet, and the APIs start uWSGI directly with four threads per process. uWSGI's
  statistics are only readable inside the container, and liveness asks the API itself instead of them.
- **What Mistral users notice:** the action `std.http` refuses addresses of the machine itself and link-local ones
  (`[action_std_http] denied_cidrs`), gives up after 60 s unless the workflow says otherwise, and refuses answers above 5 MiB. Lists
  return at most 1000 entries at a time, and requests in XML are refused.
- **What Barbican users notice:** a client that asks for API version 1.2 can only delete a secret that another service has registered
  as in use with `force`.
- **New and off:** `manifests.deployment_periodic` (mistral) gives cron triggers a server of their own, and the API stops processing
  them; `manifests.cron_db_purge` (barbican) removes rows deleted more than 90 days ago.
- **Unchanged:** the key that protects Barbican's secrets is generated once per install and never replaced. Losing it makes every
  stored secret unreadable.
- **For new installs.** Updating an existing install to these versions has not been tried.
