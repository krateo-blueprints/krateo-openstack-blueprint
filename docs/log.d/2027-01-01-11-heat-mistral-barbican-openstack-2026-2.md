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
  (`[action_std_http] denied_cidrs`) and gives up after 60 s unless the workflow says otherwise. An answer above about 1 MiB fails
  the task (a 1053 KB answer was refused): the engine stores a task's result only up to 1024 KB
  (`[engine] execution_field_size_limit_kb`), below `std.http`'s own 5 MiB. Lists
  return at most 1000 entries at a time, and requests in XML are refused.
- **Workflows that pass the user's token on stop working:** `$.openstack.auth_token`, `$.openstack.target_auth_token` and
  `$.openstack.service_catalog` are `***` in every expression now.
- **Cron triggers:** the API still starts them by default, which upstream has deprecated and will remove in its next cycle. Switch
  `manifests.deployment_periodic` on to be ready for that.
- **What Heat users notice:** the support for the service Vitrage is gone; a stack with `OS::Vitrage::Template` creates nothing there.
- **What Barbican users notice:** a client that asks for API version 1.2 can only delete a secret that another service has registered
  as in use with `force`.
- **New and off:** `manifests.deployment_periodic` (mistral) gives cron triggers a server of their own, and the API stops processing
  them; `manifests.cron_db_purge` (barbican) removes rows deleted more than 90 days ago.
- **Requests that hang:** when all threads of an API process are stuck, the process starts again by itself, after 60 s in Barbican,
  90 s in Mistral and 150 s in Heat. Mistral's API has a liveness probe now.
- **Unchanged:** the key that protects Barbican's secrets is generated once per install and never replaced. Losing it makes every
  stored secret unreadable. The form said the opposite and is corrected. A key set by hand beside the generated one is refused; an
  install that has always had its own says so with `conf.simple_crypto_own_kek: true`.
  With that switch a missing, empty or malformed key is refused too, so the generated one never takes its place unnoticed.
- **The password of the test user** of Heat and Mistral is only in the cluster while the test pod is switched on.
- **For new installs.** Updating an existing install to these versions has not been tried.
