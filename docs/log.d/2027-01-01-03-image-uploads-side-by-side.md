---
type: Log
title: Image uploads run side by side and no longer get Glance restarted
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** glance-api served one request at a time. Measured on 0.3.89: one upload at 100 KiB/s left every other request
  without an answer for 60 s, then the liveness probe had the container killed and the upload was lost; the same with four
  processes and four uploads. An upload in chunks of 1 MiB, as `python-glanceclient` and nova's snapshots send it, failed with
  "unable to receive chunked part".
- **Now:** one process with 16 threads (with 8, four slow uploads all arrived and cost 3 MiB), chunks up to 4 MiB as
  upstream, and a liveness probe that restarts glance-api when a thread is free and does not answer, not when all are busy.
  uwsgi's stats listen on the loopback address, since only the container reads them.
  A uwsgi number from a values file arrives as a whole number.
- **Tested:** images on a volume (`storage: pvc`), with Glance's 2026.1 and 2026.2 images: 8 and 18 slow uploads at once all arrived
  with the right checksum and without a restart. With images in Ceph (`glanceStore: rbd`) 16 uploads of 256 MiB at once all arrived too.
- **To know:** a client should keep its chunks at least 4 KiB below `chunked-input-limit`. With every thread taken, further requests
  wait, and after about 30 s the only pod leaves its Service and they are refused until a transfer ends. `stats-http: false` and
  `cheaper` are refused while the probe reads the stats. Where `openstack-capabilities` is installed, only the platform may set `stats`. More: `docs/configuration.md`, "uploads side by side".
- **New gate:** `hack/validate-glance-uploads.py` runs the rendered probe and plants each of the old faults.
