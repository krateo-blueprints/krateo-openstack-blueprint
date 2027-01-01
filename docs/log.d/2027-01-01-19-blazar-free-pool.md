---
type: Log
title: Blazar gets its free pool; a reservation is still not enforced
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Blazar's free pool exists.** The chart's bootstrap Job now creates the Nova aggregate `freepool` when it is missing,
  so the first compute host can be added. Blazar depends on Nova in the umbrella.
- **A reservation is not enforced.** nova-scheduler needs `BlazarFilter` from the `blazar-nova` package, which the Nova
  image does not contain. Other projects' servers can still be placed on a reserved host, and Blazar deletes them with the rest when a host
  lease ends.
