---
type: Log
title: Horizon and Skyline on OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Horizon and Skyline take openstack-helm b664a483f and the 2026.2 images.** The ingress and image-sync
  switches are gone, as upstream.
- **Horizon.** The chart takes the times of its probes (`pod.probes.dashboard.horizon`), the region a service opens in
  (`default_service_regions`), the header with the client's address (`secure_proxy_addr_header`) and the second endpoint
  type (`secondary_endpoint_type`). Every settings file in `local_settings.d` comes from one read-only volume. The secret
  key and the database password are still generated and read from mounted Secrets, and the cookie settings are unchanged.
  `manifests.certificates` is refused: `tls.oslo_db` and `secrets.tls.ca` replace it.
- **Skyline follows Keystone's catalog.** It wrote nginx's path for each service once, when its pod started. On a new
  platform that is before most services exist, so its list of machines showed an error until somebody restarted the pod. A
  container now reads the catalog every `conf.nginx.catalog_refresh_seconds` (60), and nginx reloads when it changed.
  nginx runs `conf.nginx.worker_processes` workers (2), and the API no longer logs at debug.
