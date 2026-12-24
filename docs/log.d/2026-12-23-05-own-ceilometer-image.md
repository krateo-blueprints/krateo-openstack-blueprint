---
type: Log
title: ceilometer's image is built here, with the Python libvirt module
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** the usage records of virtual machines carried no processor time (#564).
- **Why:** upstream's ceilometer image has no Python `libvirt` module, so ceilometer-compute cannot ask libvirt about a running VM.
- **Now:** `hack/image-build.yaml` builds that image from upstream's own Dockerfile with `libvirt0` and `libvirt-python` added, the
  two packages upstream's nova image has. The list accepts Debian packages for this (`system_packages`). The chart moves to the
  image in a change of its own.
