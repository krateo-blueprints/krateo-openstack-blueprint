---
type: Log
title: A port set through the Openstack resource broke every address built from it
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** a port that came from the Openstack resource, and not from a chart's defaults, ended up in the addresses as the
  text `%!f(int64=443)`. With `publicEndpoints` on, Keystone refused the public address of every service and the install
  stopped. A port set through `componentValues.<component>.endpoints` had the same effect. Every version up to 0.3.84 has this.
- **Cause:** helm reads a chart's own numbers as decimals, and a Composition's numbers reach the chart as whole numbers. The port
  lookup of helm-toolkit only formatted decimals. `helm template` with a values file always passes decimals, so no check saw it.
- **Now:** the port is formatted the same from both. `hack/validate-whole-numbers.py` renders every component chart both ways and
  requires the same result.
- Installs with the charts' own ports render as before.
