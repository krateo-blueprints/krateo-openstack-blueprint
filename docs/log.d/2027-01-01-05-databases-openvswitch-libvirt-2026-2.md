---
type: Log
title: MariaDB, Redis, Open vSwitch and libvirt move to openstack-helm of 30 December 2026
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the four charts came from openstack-helm commits of February to October 2026.
- **Now:** they stand on the commit in `hack/upstream-target.yaml`. libvirt runs the 2026.2 image (Ubuntu 26.04), libvirt 12.0.0 instead of 10.0.0. Open vSwitch and
  MariaDB keep their dated December images: upstream builds no other for 2026.2.
- **MariaDB:** the `mariadb` Service has no selector in the chart any more. `mariadb-controller` writes all of it, and keeps the
  current server while it is ready, so a server that comes back does not take the connections again. Without the controller
  (`manifests.deployment_controller`) the chart is refused, because the Service would never lead anywhere. A server that stops
  cleanly publishes its last position, and no call to the Kubernetes API waits without a limit.
- **MariaDB, helper images:** the backup client moves to Ubuntu 24.04, the metrics exporter from 0.12.1 to 0.21.0. The exporter
  reads its login from a file, so the variable with the login in it is gone, from its Secret too. The cluster-wait Job (off by default) had no image; it
  has one now, and a fixed name.
- **libvirt:** the files for Ceph are in a volume of the pod, no longer in `/var/lib/openstack-helm/compute/libvirt` on the node.
  Its configuration comes from `secret-etc.yaml`.
- **Gone, as upstream:** the image sync Jobs with `images.local_registry`, and the tolerations for the old `master` node label.
  AppArmor profiles under `pod.mandatory_access_control` are refused; they belong in `pod.security_context`.
- **Not taken from upstream:** the second MariaDB controller and its custom resource definitions (databases and users come from the
  jobs here, #228, #309), its larger memory limit for `mariadb-controller`, and Redis 4.0.1 (#131).
- **Redis keeps its data in memory only,** as before: after a restart it is empty. For Zaqar that means lost messages.
- **MariaDB, `stop.sh`:** the server no longer mounts it. No template creates it and nothing calls it, so the container had an empty
  directory there. `start.py` stops the server cleanly, as before.
- **Guards:** two gates read the selector of the `mariadb` Service from `mariadb-controller`, so they still see who waits for MariaDB.
- **Guard:** `validate-mariadb-controller-retry` also checks that a ready primary stays the primary.
