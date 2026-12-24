---
type: Log
title: One oasgen-provider per cluster, and three checks
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **README:** the KOG section no longer tells you to install oasgen-provider where Krateo's installer already brought one. It
  shows a command that looks first ([#341](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/341)).
- **Release file:** `hack/validate-console-link.py` now stages the release files and requires `compositiondefinition-openstack.yaml`
  with its two console entries, because other charts copy them from there ([#537](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/537)).
- **DNS smoke test:** after an outage, `hack/smoke-powerdns.py` waits until the zone answers instead of asking once, and prints how
  long it took ([#253](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/253)).
- **Size of the umbrella's CRD:** the check added core-provider 2.13.72's status schema and measured too little. It now uses
  2.13.187's: 73,814 bytes per served version, limit 131,072. `hack/validate-status-schema-copy.py` keeps the copy current
  ([#221](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/221)).
