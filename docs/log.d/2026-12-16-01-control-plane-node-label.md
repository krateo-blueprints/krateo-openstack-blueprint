---
type: Log
title: the control-plane node label is a setting
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **`scheduling.controlPlaneNodeLabel` replaces `openstack-control-plane=enabled`.** For clusters whose node labels cannot be
  changed: generated nodes carry only `kubernetes.io/os`, `kubernetes.io/arch` and `kubernetes.io/hostname`, so every
  control-plane pod selected a label no node could have and the umbrella refused to render for the same reason, which made
  `profile: identity` uninstallable there. `key` and `value` are set together and validated as a Kubernetes label.
  - **It moves every control-plane role of every component, and only those.** 142 `labels.<role>` entries in 35 components. The
    list is generated from the charts (`files/control-plane-roles.yaml`, `hack/gen-control-plane-roles.py`), so it cannot drift.
    The compute, openvswitch and network-node labels are unchanged.
  - **The check and the pods read one value.** The node-label precondition, its message and the
    `<release>-node-label-preconditions` ConfigMap use the setting, and so does `ha.enabled`'s three-node count.
  - **`componentValues` still wins.** The setting is merged under it. A component all of whose control-plane roles are set in
    `componentValues` is not checked against the setting; the label set there is not checked, as before. A component with a role
    left on the setting is.
  - **The default changes nothing.** Every component's spec and the umbrella's render are byte-identical to the previous
    release at `identity`, `full-strict` and `full`.
  - **A gate.** `hack/validate-control-plane-label.py` renders every pod of the identity components, hooks and tests included, and
    every chart both ways, against nodes that carry only standard labels, with mutations that must fail.
