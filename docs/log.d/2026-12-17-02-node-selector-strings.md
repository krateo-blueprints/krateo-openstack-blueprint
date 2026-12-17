---
type: Log
title: a nodeSelector label value is always a string
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **A label value such as `yes` no longer breaks the install.** The component templates wrote `{{ .Values.labels.<role>.node_selector_value }}`
  unquoted (the upstream OpenStack-Helm pattern), so YAML read `yes`, `no`, `on`, `off`, `true`, `false`, `null` and numbers as non-strings and the
  apiserver refused the Deployment: "cannot unmarshal bool into Go struct field PodSpec.spec.template.spec.nodeSelector of type string". It hit
  `scheduling.controlPlaneNodeLabel` and any `componentValues.<component>.labels.<role>.node_selector_value`; the default `enabled` was never affected.
  - **Both sides are quoted** in every template that renders a selector: 199 template files across the component charts and helm-toolkit, as `| quote` in
    the `key: value` form and `| toString` where the selector is built with `dict` (the helm-toolkit job templates and four component jobs).
  - **The default changes nothing:** every component's rendered objects, parsed, are identical to before at `identity`, `full-strict` and `full`.
  - **The node-label check already compared strings** and is now tested for each such value, with the `node-label-preconditions` ConfigMap.
  - **A gate.** `hack/validate-node-selector-strings.py` renders every component with each of `yes no on off true false null 0 1.5 010`, as the
    control-plane label and as an override, parses the output and requires strings; it fails on an unquoted template, naming the file.
