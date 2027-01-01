---
type: Log
title: The image scan's exceptions moved to the OpenStack 2026.2 images
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the scan of #667 named 39 CRITICAL findings without an exception. 38 had one under the old image tag and are re-keyed in
  `hack/image-cve-allowlist.yaml`, all with the same expiry (2027-02-15): PyJWT in 28 images, five of Pillow in Horizon, two of
  python-jose in Skyline, three of liblmdb0 in PowerDNS. One is new: Django 5.2.17 in Horizon (CVE-2026-132092).
- **Read in the images, not only in the advisories:** no service verifies a token with an HMAC algorithm beside an asymmetric one
  (PyJWT); Horizon draws a QR code with Pillow and opens no image with it; Horizon makes no query with the two Django lookups
  concerned; Skyline verifies with HS256 alone and uses no asymmetric key; PowerDNS does not load its LMDB backend.
- **No newer image helps:** 2026-12-28 is upstream's last build of each 2026.2 image, and 5.1.8 the last PowerDNS 5.1.
- **Dropped:** the anyio exceptions of Freezer and Skyline and the certifi one of ceph-config-helper. The new images carry the fix.
