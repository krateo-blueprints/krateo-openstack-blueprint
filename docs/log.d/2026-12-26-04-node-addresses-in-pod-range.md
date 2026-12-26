---
type: Log
title: "nodeCIDRs: list the nodes' second address too"
description: "The network policy of publicEndpoints also needs each node's own address in the pod range."
---
- **`publicEndpoints.networkPolicy.nodeCIDRs`: list the nodes' second address too (#311).** On a kind cluster with only the
  nodes' network listed, the DHCP, L3 and metadata agents on the node that runs RabbitMQ never became Ready
  (`RabbitMQ sockets not Established`), and those on the other nodes did. A node reaches the pods it runs itself from an
  address of the pod range (`10.244.2.1` there), which the policy refused. With that address added as a `/32` per node, the
  same agents connected within a minute. The README and the settings' descriptions now say so. No template changed.
