---
type: Log
title: The approval for the compute tier
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Change to know about: the approval for the compute tier.** The approval for the compute tier applies to the profiles
  `full` and `full-strict`, and to component lists that include Nova. To give it, a user with the capability
  `approve-compute-tier` sets the annotation `openstack.krateo.io/compute-approved` on the `Openstack` object. README,
  "The compute tier needs an approval".
