---
type: Log
title: VMs get their cpu, memory, disk and network measurements
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** ceilometer recorded that a VM exists, but nothing about its use. The upstream image lacks the Python libvirt
  module, so `ceilometer-compute` skipped every libvirt pollster ([#564](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/564)).
- **Now:** all ceilometer pods run the image built here, which has it.
- **Measured on a machine:** with this repository's libvirt settings, a client running as root may open libvirt read-only, which is
  what `ceilometer-compute` does. Any other user is refused, because libvirt asks polkit about read-only access unless
  `auth_unix_ro` is `none`. Whoever makes that pod run as another user has to set it.
- **Upgrading:** ceilometer's pods restart. libvirt's do not.
