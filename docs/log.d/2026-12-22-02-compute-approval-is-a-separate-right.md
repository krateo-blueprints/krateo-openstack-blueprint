---
type: Log
title: approving the compute tier is a right of its own
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the full profile (compute tier) needs the annotation `openstack.krateo.io/compute-approved`, but whoever could
  create or change an `Openstack` object could also set it, and so approve their own request.
- **Now:** only a holder of the new capability `approve-compute-tier` (the verb `approve` on `openstacks`) may set or change
  the annotation. It goes to `org-admin`, not to `operator` or `tenant-admin`. Cluster administrators have it already.
- **Unchanged:** an approved installation is edited as before, by its users and by the controllers. Anyone who may change
  the object may remove the approval while the full profile is off.
- **`decommission`:** its description now says that the step-up sign-in is enforced by the platform's gated actions, where they
  are on, and not by this blueprint. Its behaviour has not changed.
- **Upgrading:** installations that carry the annotation keep it. An automation that creates full-profile installations
  with the annotation needs the new capability, or an approver sets the annotation first.
