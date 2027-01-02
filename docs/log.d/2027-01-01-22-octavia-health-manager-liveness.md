---
type: Log
title: Octavia's health manager starts again when one of its processes ends, and every program's way to start processes is recorded
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **A liveness probe for Octavia's health manager.** In 2026.2 the program runs on when its heartbeat listener ends, and a listener whose
  process pool lost a worker refuses every later heartbeat: no working failover, and nobody notices. Readiness does not show it, because
  the pool's workers hold the listener's socket. Measured in the 2026.2 image: with the listener killed, the main process went on and the
  port stayed taken; the new probe fails then, and when a pool worker is killed. It looks at processes only, so an outage of the
  database or of RabbitMQ restarts nothing. Octavia's master ends by itself when the listener does (3de1a1aa), 2026.2 does not.
- **Every program of the 2026.2 images was checked** for the fault of the metering workers (entry before this one). All of them have Python
  3.14 except Gnocchi's, which have 3.12. Only Aodh, Ceilometer and CloudKitty are affected. Their fault and its fix are now
  measured: a killed worker never came back without the file, and came back and logged with it.
- **Not affected:** everything that uses oslo.service 2026.2 (it asks for fork), all of Octavia, Nova's and Ironic's console proxies,
  Swift, and the APIs under uWSGI.
- **Masakari brings Nova:** it asks Nova for every host and moves the machines through it. An order with `masakari` therefore needs
  the approval for the compute tier now, like `watcher`.
- **The guard:** `hack/process-start.yaml` names every program with the line in its source. A program that is not in it, or an image of
  another OpenStack release, fails `hack/validate-cotyledon-fork.py`, which also runs the new probe against made-up process lists.
