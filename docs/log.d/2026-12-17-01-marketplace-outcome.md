---
type: Log
title: the umbrella declares itself a Marketplace outcome
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **`openstack` is an outcome.** Its `Chart.yaml` annotations gain `krateo.io/kind: outcome` and `krateo.io/category` is now `environment` (a
  working place made of several things; was `application`), so the Marketplace lists it. `krateo.io/maturity: stable` is unchanged.
  - **What it requires.** `krateo.io/requires-crd` lists the External Secrets CRDs the default install is refused without
    (`externalsecrets`, `secretstores`, `passwords.generators`, `sshkeys.generators`), and `krateo.io/requires-core-provider: '>= 2.13.0'`,
    the minimum the node-label check documents. CRDs that only an opt-in needs (Gateway API, cert-manager, alert-provider, neutron-kog) are not listed.
  - **`krateo.io/creates` is not written;** the publish step stamps it. The component charts and the capabilities chart are unchanged.
  - **The render is unchanged:** annotations are not rendered into any object.
