---
type: Log
title: The Rally helm test pods are removed
description: "No chart carries the Rally helm test pod or its Ubuntu 18.04 image any more."
---
- **The Rally helm test pods are removed (#330).** Their image, `xrally-openstack:2.0.0`, is Ubuntu 18.04, past end of support,
  and nothing here runs `helm test`. `images.tags.test` and `manifests.pod_rally_test` are gone from the charts that had them.
- **Upgrading:** `componentValues.<component>.manifests.pod_rally_test: true` is now refused; unset it or set it to `false` before
  you upgrade. An `images.tags.test` override in those charts is no longer used.
