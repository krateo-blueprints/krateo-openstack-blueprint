---
type: Log
title: VMs get their usage records in gnocchi
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** ceilometer ran and gnocchi ran, but no VM ever had a usage record. gnocchi answered 400 to every
  sample about a VM: `required key not provided @ data['flavor_id']`.
- **Why:** gnocchi requires a VM's `flavor_id` and `flavor_name`. The samples carry them under these names, but the
  chart's `conf.gnocchi_resources` still looked for older ones and did not map `flavor_name` at all.
- **Now:** the VM attributes and the samples' metadata are those of ceilometer 2026.1. A gate checks that the two agree.
- **Not changed:** what is read from the hypervisor itself, such as CPU time, is still missing. The ceilometer image has
  no libvirt module for Python.
- **Upgrading:** nothing to set. Records start with the next sample; earlier usage is not added.
