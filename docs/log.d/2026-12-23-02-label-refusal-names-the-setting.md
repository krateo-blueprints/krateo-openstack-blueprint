---
type: Log
title: the refusal for a missing control-plane label names the setting that avoids it
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** where no node carries `openstack-control-plane=enabled`, the umbrella refuses to render and says how to
  label the nodes. On nodes that cannot be labelled that was no help, although `scheduling.controlPlaneNodeLabel` exists for them.
- **Now:** the message also names that setting, with the lines to add. It appears only when the control-plane label is missing:
  the compute, network-node and openvswitch labels have no such setting.
- **Upgrading:** nothing to set. The label required by default stays the same.
