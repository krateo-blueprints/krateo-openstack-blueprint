---
type: Log
title: the blueprint conforms to contract v2, and the approval right has an API group of its own
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Approval of the compute tier:** 0.3.79 asked for the verb `approve` on `openstacks`. The contract does not know that verb,
  and a role that grants every verb in `composition.krateo.io` held it unasked. Now it is `update` on `computetiers` in
  `approvals.openstack.krateo.io`, still granted by the capability `approve-compute-tier` to `org-admin` only.
- **Contract:** `blueprintContract` in the chart's values now carries `capabilities` (a generated copy; the per-cluster chart
  stays the one source) and `ticketing.routing.queue`. 0.3.76 to 0.3.79 lacked both.
- **Addresses in the descriptor:** they pointed at `skyline.openstack.example.com`. They are now the installation's own Horizon
  and Keystone addresses wherever it has public ones.
- **Horizon:** `conf.horizon.local_settings.config.raw` writes valid Python for true, false and null. After a WebSSO sign-in
  Horizon uses its own Keystone address, not the one in the browser's Referer header (`WEBSSO_USE_HTTP_REFERER`).
- **Upgrading:** a role of your own that grants `approve` on `openstacks` no longer approves; grant the new right instead.
  Set `ticketing.routing.queue` if your help desk uses another name than `openstack-support`. The Horizon pods restart once.
