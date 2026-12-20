---
type: Log
title: agents fall back to the Kubernetes node name when the node has no FQDN
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **The failure:** inside a tenant's virtual cluster (vcluster) neutron-openvswitch-agent crash-looped at startup with
  `Value for option host ... is not a valid host address` (an empty value), on two GKE runs. vcluster syncs the
  hostNetwork pod with `dnsPolicy: None` and only the `*.cluster.local` search domains, so the node's own search domains
  are gone and `hostname --fqdn` printed nothing; the init wrote `host = ` into the agent's drop-in.
- **The change:** one rule, `helm-toolkit.scripts.agent_host`: use `hostname --fqdn` when it prints a value; only when it
  prints nothing or fails, use the Kubernetes node name (`NODE_NAME`, from `spec.nodeName` through the downward API);
  when both are empty the init stops with a message naming both sources. One log line says which was used. Every
  script that derived a host from `hostname --fqdn` includes it: the neutron dhcp, l3, metadata, openvswitch, sriov, ovn-vpn
  and ironic agents, nova-compute, manila-share and libvirt's certificate init, and each of those init containers
  (including the byLabel override DaemonSets) gets `NODE_NAME`. Neutron's and nova-compute's hosts are matched
  for port binding, so none of them has a copy of the rule.
- **Where it works already:** nothing changes. The written drop-ins are byte-for-byte what `host = $(hostname --fqdn)`
  wrote, so running agents keep their names.
- **The guard:** `hack/validate-agent-host.py` fails on any `hostname --fqdn` outside the helper, on a container that runs
  the helper without `NODE_NAME` from `spec.nodeName` (neutron's agents, a byLabel override, nova, manila as a Deployment
  and a StatefulSet, libvirt), and runs the rule under a stand-in `hostname` for the four cases. It fails on the previous
  main.
- **The probes:** neutron's and nova-compute's RPC probes named the server by recomputing the FQDN, which an agent
  registered under its node name would not match. They now read the agent's configured `host` (the drop-in its init wrote, passed to
  the probe as a `--config-file`) and recompute only when none is configured, so `use_fqdn: false` and clusters that set no host
  behave as before.
