---
type: Log
title: br-ex gets a wire, and neutron-kog creates the external networks
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **br-ex had no wire, so floating IPs reached nothing (#307, P0).** neutron's br-ex was created with no uplink, and two traps sat
  in the OVS agent's init:
  - **A missing uplink NIC was skipped without a word.**
  - **`migrate_ip_from_nic` moves a NIC's address to the bridge but not its routes,** so br-ex on a node's primary NIC cuts the
    node off.
- **The inputs (Diego's design, #307):** `external.uplinks` (`default`, `byLabel`, `byHost`), `external.mtu` and
  `external.networks[]`. Unset, nothing changes. The README's "External networks" has the prerequisites and the full table.
  - **Uplinks:** neutron's `auto_bridge_add` for br-ex, one helm-toolkit DaemonSet override (and so one OVS agent DaemonSet with
    its own `neutron-etc` Secret) per `byLabel` and `byHost` entry.
  - **`mtu`:** ML2 `physical_network_mtus external:<mtu>`.
  - **`networks`:** one `NeutronNetwork` and one `NeutronSubnet` per entry, rendered by the umbrella for neutron-kog (0.2.0 or
    later) to create and keep in line. This replaces the plan's post-install hook Job (Diego, 2026-11-28: Jobs only when strictly
    needed). A subnet appears one reconcile after its network, once neutron-kog has reported the network's id, and the umbrella
    is not Ready until it does (`openstack-external-networks-pending`).
  - **Credentials:** the networks are created through neutron-kog's auth proxy with the admin clouds.yaml that
    `kogCredentials.enabled` renders (`openstack-kog-clouds`), so `external.networks` needs it.
  - **Removing a network** removes its CRs, and neutron-kog asks neutron to delete it. The plan's "left in place" went with the Job.
- **The render is refused, naming the field,** for a duplicate name, an unknown physnet, a vlan without a segment or a flat with
  one, a gateway inside a pool, a pool outside the cidr or overlapping another, networks without an uplink, and, added here,
  neutron not selected, `kogCredentials` off, a cidr that is not IPv4, a gateway outside the cidr and a pool whose start is after
  its end. On a cluster it is also refused while the neutron-kog CRDs lack the provider fields, which an older operator
  would silently drop. Absent CRDs are not refused but deferred (a fresh install needs the Secret the same install creates): the
  networks are listed in `openstack-external-networks-pending` with the reason "waiting for neutron-kog's CRDs", the umbrella
  reports Creating, and everything else installs.
- **The OVS agent's init refuses to start (upstream divergence `neutron-307`)** when a configured uplink does not exist, carries
  the default route, or holds an IPv4 address.
- **Network nodes.** neutron's L3, DHCP and metadata agents and its netns cleanup schedule on `openstack-network-node=enabled`
  instead of `openstack-control-plane`. The colocation rule becomes "every network node carries `openvswitch`".
  `profile: full-strict` needs all four labels, no longer three.
  - **Upgrading:** label the nodes for the agents first (`openstack-network-node=enabled openvswitch=enabled`). Until a node
    carries the label the upgrade is refused: the Composition reports Ready=False naming the label, and the deployed agents keep
    running (read from core-provider's source, not measured).
- **A vlan network** adds `vlan` to the ML2 type drivers and its physnet to `network_vlan_ranges`.
- **Known limit:** a VLAN or tunnel network's `segmentationId` must not be edited after creation (oasgen-provider#960).
- **The guard:** `hack/validate-external-network.py`, in capability-roles. It checks eight things:
  - off is byte-identical: the umbrella's manifest and every component's spec equal those of a copy with the feature cut out;
  - the value mapping, and that `componentValues` wins;
  - neutron rendered with it: each override's own Secret and DaemonSet selector, the MTU and the vlan driver, the four agents'
    selectors;
  - each render refusal;
  - the CRs' shape, from the README's own example;
  - the cluster reads with the lookups stood in for: the subnet waiting for its network, keeping its id, the CRD checks and the
    health projection;
  - the init's uplink loop run against stand-ins for `ip` and `ovs-vsctl`;
  - mutants of each refusal, each guard, the merge and the CR fields.
- **Not measured on a cluster:** neutron-kog's reconcile of these CRs, the controller's access to create and read them, and
  traffic through a floating IP. The P1 test recipe is a separate change.
