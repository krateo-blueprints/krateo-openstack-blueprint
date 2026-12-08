---
type: Log
title: a failed umbrella render freezes the release, it does not uninstall it
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Chart comments said a render error uninstalls the release (#498).** They cited #68, which is a different mechanism.
  - **Two mechanisms:** a manifest that still renders but omits a component prunes it (#68). A render that errors is refused by
    core-provider before any upgrade: the release stays at its deployed revision with `Ready=False/Unavailable` carrying the
    chart's message, no later change applies until the cause is fixed, and it retries every reconcile. The only uninstall is Delete.
  - **Source:** core-provider at 83fb858 (`composition.go:521-526`, `1876`), read from source, not measured on a cluster.
  - **The fix:** comments in `_helpers.tpl`, `compositions.yaml`, `node-reader-rbac.yaml` and the README; no code changed, and
    `helm template` is byte-identical before and after. The guards stay: a render that errors blocks every later change.
