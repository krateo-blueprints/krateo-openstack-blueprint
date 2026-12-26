---
type: Log
title: "publicEndpoints: tested on a cluster"
description: "The public addresses through a Gateway were installed and called on a cluster for the first time."
---
- **`publicEndpoints`: tested on a cluster (#311, #596).** A new installation with `profile: full-strict` behind a Gateway (kind, Kubernetes
  1.36, agentgateway, cert-manager with a private CA): 49 checks passed, none failed, nothing was changed by hand. Every routed service
  answered through its public address, a browser signed in to Horizon, and the network policy refused other namespaces. The README says
  what was tested and what was not (a cloud's load balancer, an ACME issuer, another Gateway implementation, switching it on later).
