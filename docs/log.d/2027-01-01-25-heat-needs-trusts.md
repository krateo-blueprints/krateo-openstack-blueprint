---
type: Log
title: An order with Heat is refused where Keystone's settings leave Heat unable to work
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Trusts refused:** an order that selects heat is refused when keystone's `conf.policy` sets `identity:create_trust` to `"!"`.
  Heat makes a trust for every stack, so until now such an order installed a Heat that could not create any.
- **`ec2credential` left out:** it is also refused when keystone's `conf.keystone.auth.methods` is set without
  `ec2credential`. Keystone 2026.2 then refuses the signed addresses that alarms and machines use to report to a stack.
- **Both count heat however it was selected,** by a profile, by `enabled` or by another component, and both work without
  `accessEndLimitSeconds`, which refuses heat as before.
- **`accessEndLimitSeconds`:** a null `conf.keystone.auth` now counts as not set. Keystone's own sign-in methods apply then,
  and they allow `oauth1`, so the limit refuses the order. Before, it accepted it.
- **Documented:** which functions of Aodh, Mistral, Zaqar, Freezer and Glance do not work when trusts are refused
  (docs/configuration.md, "Heat and trusts: what they need from Keystone"). Magnum 2026.2 no longer makes trusts.
