---
type: Log
title: Blazar is not part of this release
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Blazar is not part of this release.** nova-scheduler needs `BlazarFilter` from the `blazar-nova` package to enforce a
  reservation, and the Nova image does not contain it. Other projects' servers could be placed on a reserved host, and the end
  of a host reservation deletes every server on it. No profile selects Blazar, an order that lists it in `enabled` is refused
  with that reason, and its chart is not published. It returns once an enforced reservation has passed a test.
- **In the chart, which stays in the repository:** the bootstrap Job creates the Nova aggregate `freepool` when it is missing,
  so that a first compute host can be added, and Blazar depends on Nova in the umbrella.
