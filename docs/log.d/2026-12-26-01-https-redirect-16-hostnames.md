---
type: Log
title: publicEndpoints with more than 16 services could not be installed
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** the route that redirects HTTP to HTTPS named every public hostname. The Gateway API admits 16 hostnames per
  HTTPRoute, and `full-strict` has 24, so the API server refused the route and the first install failed again and again
  (`spec.hostnames: Too many: 24: must have at most 16 items`). Every version with `publicEndpoints` up to 0.3.84 has this.
- **Now:** one redirect route per 16 hostnames: `openstack-gateway-https-redirect`, then `openstack-gateway-https-redirect-2`.
- `hack/validate-public-endpoints.py` refuses a route over the Gateway API's limits, and a public hostname that is served over
  HTTPS and not redirected from HTTP. Until now nothing had applied these objects to an API server.
- Installs without `publicEndpoints`, or with at most 16 public services, render as before.
