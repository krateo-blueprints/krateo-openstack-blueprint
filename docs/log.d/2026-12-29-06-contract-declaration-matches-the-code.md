---
type: Log
title: The integration declaration says only what the code does
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** `blueprintContract` declared more than the chart and its companions do: CMP roles mapped to `admin`,
  which sign-in never gives; reader roles without their condition; a realm (`org-realm`) nothing creates;
  `tagging.remediation: true` with no template writing tags; usage dimensions (`flavor`, `volume_type`) and three
  capacity metrics the usage collector does not send (the capacity calls are admin-only under the default policies,
  which no chart here overrides). Reported by the CMP integration, read from source.
- **Now:** `tenant-admin` and `org-admin` map to `member`; the reader roles say they apply only where a reader group is
  configured for sign-in; `realmRef` is unset (the organisation's realm); `remediation: false` (here and in the order
  defaults); the dimensions and the capacity metrics are gone.
- **Still to do:** setting an instance's tags on the resources and carrying changes, and the back-channel logout switch,
  as issues of their own; the two dimensions belong to the collector.
