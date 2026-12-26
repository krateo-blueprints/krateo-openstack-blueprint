---
type: Log
title: The console and Keystone addresses follow baseDomain without Horizon too
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** with `publicEndpoints` on, the descriptor and `status.url` named this installation's addresses only when Horizon
  was selected. Without it, even Keystone's address stayed `example.com` (#526).
- **Now:** Keystone's address follows `baseDomain` by itself. With a public Skyline and no Horizon, the deep link and
  `status.url` are `https://skyline.<baseDomain>`. An address you set yourself is kept, and without `publicEndpoints` nothing changes.
