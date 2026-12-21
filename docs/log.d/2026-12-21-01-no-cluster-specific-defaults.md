---
type: Log
title: no chart ships a StorageClass name or DNS address that belongs to one cluster
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **The defaults removed:** swift's `ring.shared_storage.storageClassName` (`nfs-provisioner`), MariaDB's
  `volume.backup.class_name` and cinder's `backup.posix.volume.class_name` and `conversion.volume.class_name` (`general`),
  and ironic's `network.pxe.neutron_subnet_dns_nameserver` (one cluster's DNS address). On a cluster without those classes
  the claims stay `Pending`; a wrong DNS server fails only when a bare-metal node needs it.
- **Now required, with a refusal that names the key:** swift's class, because the volume is shared by several pods and a default
  class usually cannot do that, and ironic's DNS server, unless the Job that uses it is off.
- **Now the cluster's default class:** the three optional claims, as MariaDB's and RabbitMQ's data volumes already do.
- **Upgrading:** an install that runs swift or ironic must set its value before the upgrade: for swift the class its volume
  uses now. An install with one of the three optional claims on a class called `general` must name it, because a claim's
  class cannot be changed. All three are off by default.
- **The guard:** `hack/validate-required-values.py` scans every component chart for a StorageClass name, and renders the two
  refusals and the three claims. It fails on the previous main for all five values.
