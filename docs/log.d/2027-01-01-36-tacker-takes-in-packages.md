---
type: Log
title: Tacker takes in VNF packages
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Fixed:** with Tacker of OpenStack 2026.2 an uploaded VNF package stayed `CREATED`: Tacker's installed package does not
  contain a file it reads, the ETSI SOL001 common types
  ([upstream bug 2065462](https://bugs.launchpad.net/tacker/+bug/2065462)). The Tacker chart now carries that file,
  under ETSI's copyright notice, and puts it in place when `tacker-server` and `tacker-conductor` start.
