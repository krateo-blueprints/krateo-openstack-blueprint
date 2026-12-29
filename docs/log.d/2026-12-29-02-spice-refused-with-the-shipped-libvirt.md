---
type: Log
title: SPICE consoles are refused with the libvirt image this blueprint ships
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** `componentValues.nova.console.console_kind: spice` rendered, but the libvirt image's QEMU has no SPICE or
  QXL module: nova-compute failed every new server ("spice graphics are not supported with this QEMU"), and a server
  built under noVNC went to ERROR on a hard reboot after the switch (measured 29 Dec 2026 on 0.3.86-dev.g765dca6).
- **Now:** templates/console-kind.yaml refuses `spice` unless `componentValues.libvirt.images.tags.libvirt` names an
  image of one's own. The refusal is a template, so it holds without the schema and without `publicEndpoints`.
- **Also:** the same run measured noVNC and serial end to end (route, session, bad token, bad origin, browser, idle
  cut). hack/validate-console-kind.sh renders the cases; hack/validate-public-endpoints.py checks the SPICE route with
  an image of one's own.
