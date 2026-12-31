---
type: Log
title: The declaration carries a link only when its address is set
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the published descriptor carried `*.example.com` addresses where the installation had no public address, and a
  `token-rescope` step before the redirect that nothing performs. Nothing said that events and alerts are not provided.
- **Now:** the descriptor leaves out `sso.deepLink` and `sso.logout.backchannelLogoutUrl` when it has no address for them,
  and never publishes a `token-rescope` step, also for an instance that stores the earlier default. The documentation says
  that this blueprint records no events or alerts on the instance. `hack/validate-rolemapping.py` now fails on a native
  role sign-in does not give.
- **Limit:** without a public address the descriptor does not satisfy the contract v2 schema, which requires both links.
