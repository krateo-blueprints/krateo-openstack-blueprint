---
type: Log
title: A public Ironic needs the platform's confirmation
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** with `publicEndpoints.enabled` and `ironic` selected, the order is refused until
  `publicEndpoints.ironicWithoutSignIn` is `true`. Only the platform may set it.
- **Why:** Ironic has addresses that work without signing in, because servers use them while they start.
- **An order that has to be changed:** one that already has both publicEndpoints and ironic.
- **Also documented:** an image upload that is already running when `accessEndLimitSeconds` runs out may finish
  (`docs/configuration.md`).
