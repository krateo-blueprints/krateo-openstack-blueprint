---
type: Log
title: Every image moves to the 2026-12-28 upstream builds
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the charts ran the openstack-helm images of 2026-11-17 (2026.1) and 2026-10-30 (MariaDB, Open vSwitch,
  Selenium), built before the 2026.1 constraints moved keystonemiddleware to 12.1.1 (OSSA-2026-052) and before the
  stable/2026.1 fixes for OSSA-2026-055 to -059 and -061. Our own builds (barbican, cloudkitty, masakari, ceilometer,
  gnocchi) carried keystonemiddleware 12.1.0 as well; ironic's conductor ran nginx 1.13.3 (2017) (#617).
- **Now:** `quay.io/airshipit/*` at `2026.1-ubuntu_noble-20261228` and `ubuntu_noble-20261228`; our own images at their
  2026-12-29 rebuilds (#619, #623; keystonemiddleware 12.1.1 measured in each); ironic's nginx 1.30.9 (its conf passes
  `nginx -t`) and dep_check on the noble kubernetes-entrypoint; octavia's openvswitch on noble; PowerDNS 4.9.21; the
  ceph-config-helper at 20.2.4. `hack/openstack-constraints.yaml` pins requirements 0f83fba3 (the 12.1.1 bump) and the
  inventory, versions and supply-chain notes are regenerated and re-measured.
- **Left out:** OSSA-2026-060 (glance_store) has no 2026.1 release yet; the default glance store is not affected.
  RabbitMQ 3.10.18 is out of support (#618).
