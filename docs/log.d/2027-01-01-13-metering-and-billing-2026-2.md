---
type: Log
title: Aodh, Ceilometer, Gnocchi, CloudKitty and Watcher move to openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Aodh, Ceilometer, Gnocchi, CloudKitty and Watcher** stand on openstack-helm b664a483f (2026-12-30) and take images for
  OpenStack 2026.2: this repository's own builds for Ceilometer and Gnocchi, upstream's for the others. Their APIs run under uWSGI,
  CloudKitty's processor and Watcher's applier run as StatefulSets, and the configuration is a Secret. Updating these charts from
  0.3.x is not tested.
- **Prices were missing.** CloudKitty asked Gnocchi for one-hour values while Ceilometer stores five-minute ones, so Gnocchi refused
  the query and nothing in such a project was priced, before this move too. Each metric in `conf.processor_metrics` now names its
  granularity. If you replace that text, give every metric `force_granularity: 300`. Found by reading the sources.
- **Ceilometer** takes upstream's meters and Gnocchi resource types, which now carry the metadata added here before, and also
  send capacity and load balancer, DNS zone and share metrics. Cumulative meters use the archive policy `ceilometer-low-rate`, which
  upstream's chart names but does not define. Publishers stay `gnocchi://` only (#294).
- **The guard:** `hack/validate-metering-prices.py`: every archive policy in use is defined, and every price rule finds its measures.
- **A volume handed to another project** is now billed to its new owner (Ceilometer 2026.2 updates the owner); before, the first
  owner went on paying. The hours that were not rated yet at the handover are billed to nobody (from the source, not run).
- **An hour is priced at the first five-minute value in it** (from CloudKitty's source).
- **Network traffic has no price**, as before: the rules name `network.*.bytes.rate`, which libvirt does not deliver.
- **uWSGI settings** as for Keystone: statistics on 127.0.0.1 only, four threads, and a worker with every thread stuck starts
  again. Aodh's API probe asks `/healthcheck`, so that it passes only when a worker answers, and its API no longer runs as root.
  Gnocchi's API still replaces a worker above `conf.api_worker_reload_on_rss_mb` (#480), and a query may take 300 s.
- **Not taken from upstream:** the waits on its identity controller's custom resources and its database and message queue
  resources; the role `ResellerAdmin` for Ceilometer without Swift; the Secret of a Keystone test user that nothing reads. The jobs
  and the generated credentials stay (#228, #309).
