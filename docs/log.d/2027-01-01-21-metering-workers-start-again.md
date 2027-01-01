---
type: Log
title: The metering workers are started again when they end, and CloudKitty waits for Gnocchi
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Found in the 2026.2 test:** CloudKitty's processor asked Gnocchi before it was up, its worker ended, and two hours later nothing
  had been rated. The pod went on running, not Ready.
- **Why it did not recover:** the 2026.2 images have Python 3.14, which starts worker processes with a fork server. The library
  cotyledon, which Aodh, Ceilometer and CloudKitty use for their workers, then never learns that a worker has ended. In normal operation,
  one outage of Gnocchi would have stopped the rating for good. For the same reason these workers logged nothing below WARNING.
- **The fix:** these eight workloads choose `fork`, the way before Python 3.14, with a small `sitecustomize.py` on `PYTHONPATH`
  (`helm-toolkit.scripts.python_fork`). Nova, Octavia, Ironic and oslo.service 2026.2 choose it in their own code. Found by reading the
  sources; the next test run ends workers and takes Gnocchi away for some minutes. It can go once cotyledon chooses fork itself
  (https://github.com/sileht/cotyledon/pull/94).
- **CloudKitty brings Gnocchi:** an order with `cloudkitty` now includes `gnocchi`, and the processor waits for its API. With
  another collector and another fetcher (`conf.cloudkitty.collect.collector`, `conf.cloudkitty.fetcher.backend`) it does not wait.
- **Watcher brings Nova:** every Watcher audit starts from the hypervisors and machines in Nova and fails without it. An order with
  `watcher` therefore needs the approval for the compute tier now.
- **The workers' readiness probe** no longer prints library warnings, which hid its reason in the pod's events.
- **The guard:** `hack/validate-cotyledon-fork.py`.
