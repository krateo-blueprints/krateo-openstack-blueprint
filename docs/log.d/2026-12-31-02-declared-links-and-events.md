---
type: Log
title: The declaration carries a link only when its address is set
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the published descriptor carried `*.example.com` addresses where the installation had no public address, and a
  `token-rescope` step before the redirect that nothing performs. Nothing said that events and alerts are not provided.
- **Now:** the descriptor is published only with this installation's own addresses for both `sso.deepLink` and the logout
  address; without them no descriptor ConfigMap is rendered, `NOTES.txt` names the settings, and an upgrade removes the one an
  earlier release published. `console.url` alone is not enough: set `blueprintContract.sso.logout.backchannelLogoutUrl` too,
  or enable `publicEndpoints` with Horizon. `status.url` and `status.ticketing.queue` are unchanged. A `token-rescope` step is
  never published, also for an instance that stores the earlier default. The documentation says that this blueprint records no
  events or alerts on the instance. `hack/validate-rolemapping.py` now fails on a native role sign-in does not give, and
  `hack/validate-blueprint-contract.py` validates the published descriptor with the contract validator of
  blueprint-contract-spec 2.0.0.
