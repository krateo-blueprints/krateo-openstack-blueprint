---
type: Log
title: The helper images the December move left behind
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** openstack-monitoring still ran the openstack-client of 2026-11-17, and several helper images were behind:
  kubernetes-entrypoint (October), ceph-config-helper and the MariaDB backup image on jammy, the OpenTelemetry
  collector 0.165.0, and in the mariadb chart mysqld-exporter 0.12.1 and the 11.4.8 image of December 2025 for its
  exporter user (#617).
- **Now:** kubernetes-entrypoint of 9 December in every chart; ceph-config-helper on noble with the same Ceph 20.2.4;
  the MariaDB backup on the noble porthole-mysqlclient-utility; the collector at 0.167.0; the mariadb chart on
  mysqld-exporter 0.21.0 and on the server's MariaDB build. `hack/gen-image-inventory.py` fails when a chart stays on an
  older dated or commit build of an image than another chart pins.
- **Left out:** netoffload 1.1.0 publishes no image under that tag.
- **Tested on a kind cluster:** a fresh install from the branch reached 33 of 33 components Ready, after the backup claim
  was bound by hand (#640) and `conf.backup.enabled` was set in the order; a volume was created, and the 0.21.0 exporter
  reported `mysql_up 1`. In a separate run the backup job of the noble image completed and its archive was restored.
- **Not tested:** an update as a release gate. In one update from 0.3.89, Cyborg did not become Ready again.
