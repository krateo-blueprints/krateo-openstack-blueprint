---
type: Log
title: The label refusal names its ways out first
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **The label refusal names its ways out first.** When nodes lack a label the selected components need, the refusal now starts with the `kubectl label` command and, for the control-plane label, the setting `spec.scheduling.controlPlaneNodeLabel`; the list of components and the reasons follow. The message reaches the reader as a Kubernetes event cut at 1024 bytes, and the setting used to fall behind the cut.
