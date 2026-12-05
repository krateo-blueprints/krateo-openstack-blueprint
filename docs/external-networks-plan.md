---
type: Architecture
title: krateo-openstack-blueprint — external networking plan (#307)
description: The phases of external networking (provider networks and floating IPs), what P0 built, the tenant floating-IP wiring for P1, the dependencies with versions, the live-run recipe and the upgrade behaviour of the label move.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack
tags: [openstack, neutron, external-network, floating-ip, plan]
timestamp: 2026-11-28T00:00:00Z
---

# External networking: plan (#307)

This is the plan of record for issue #307, committed with its P0 so it is reviewed next to the code it describes. Decisions are
Diego's, from the issue's tracking comment (2026-11-19) and its decision comment (2026-11-28, "external networks are declared
through neutron-kog, not created by a hook Job").

## 1. Scope and phases

ML2/OVS stays. First an L2 provider network, then L3 high availability, then BGP in a later phase. OVN is a separate future track.

| Phase | Delivers | Acceptance |
|---|---|---|
| **P0** inputs and guards | The umbrella inputs `external.uplinks`, `external.mtu` and `external.networks[]`; the external networks as neutron-kog CRs; the render refusals; the OVS agent's uplink guards; the L3, DHCP and metadata agents on `openstack-network-node`; the gate. | `hack/validate-external-network.py` and the gates it touches pass in CI. Nothing is claimed about a cluster. |
| **P1** the test recipe and the dp303 extension | The live-run recipe (section 5), and dp303 extended past ping and SSH from the router namespace to a floating IP reached from outside the cluster. | On the live run: a router with an external gateway and a `NeutronFloatingIP` on the server's port, both created by KOG CRs. Ping and SSH reach the floating IP from the endpoint host. SNAT egress: a server with a floating IP egresses from that floating IP, so the SNAT check uses a second server without one, whose connection to the endpoint host must arrive from the router's gateway IP, and the floating-IP server is the control (its connection arrives from its floating IP). Negatives, each its own check: the floating IP disassociated as a CR update (`port_id` dropped) leaves the address unreachable; the floating IP removed as a CR delete does too; with the SSH rule removed SSH is refused. |
| **P2** `l3_ha` | L3 high availability with VRRP, on at least two network nodes. | Kill the VRRP master's node: the floating IP answers again within a stated bound. |
| **P3** the lab NIC and VLAN path | The real NIC and switch-VLAN path, on the lab's third vNIC per blade (#306). The plan states the blades' provider subnet and mask; `external.networks[].allocationPools` is the one machine-readable place the floating-IP pools are declared, and the ironic chart constrains its VIP probe to avoid them. The provider vNIC carries no IPv4 address, which P0's init guard enforces. | A floating IP reaches a guest through a physical NIC and a VLAN. |
| **P4** BGP | BGP for the external network. neutron-bgp-dragent is not in the current neutron image, so this phase starts by deciding the image. | Defined when P4 starts. |
| **OVN** (separate track) | OVN as an alternative to ML2/OVS. | Defined when the track starts. |

## 2. P0 as built in this PR

The README section [External networks](../README.md#external-networks-provider-networks-and-floating-ips-307) is the reference:
the inputs, the network prerequisites, the refusals, the init guards, the label move and its upgrade note, and what removing a
network does. In short:

- the networks are `NeutronNetwork` and `NeutronSubnet` CRs the umbrella renders, which neutron-kog creates, not a Job;
- the OVS agent's init refuses an uplink that does not exist, carries the default route or holds an IPv4 address (upstream
  divergence `neutron-307`);
- `hack/validate-external-network.py` checks it, with mutants of every refusal and guard.
- **Fresh install order:** one spec with `kogCredentials.enabled` and `external.networks` works. neutron-kog needs the
  `openstack-kog-clouds` Secret the same install creates, so absent neutron-kog CRDs defer the networks (listed in
  `openstack-external-networks-pending` with the reason "waiting for neutron-kog's CRDs"; the umbrella reports Creating, the rest
  installs) instead of refusing the render. CRDs that are present but lack the provider fields are still refused.

## 3. The tenant floating-IP wiring (P1)

A tenant boots a server with a floating IP through KOG CRs only, in this order:

1. A `NeutronPort` carries the security groups.
2. The `NovaServer` is created with `networks` naming that port:

   ```yaml
   networks:
     - port: <the NeutronPort's status.port.id>
   ```

3. A `NeutronFloatingIP` takes the same port id.

There is no lookup by `device_id`. A lookup returns a list, and "exactly one port for this device" is an assumption that holds
until it does not. A port id the tenant declared is a fact; one found by a query is a bet.

**Dependency:** nova-kog 0.1.13, which adds `port` to the `Network` item (krateo-blueprints/openstack-nova-operator-kog#283).
At nova-kog's 634faa0 a `Network` item carries only `uuid`. From Nova's source, `port` is part of the base 2.1 `networks` schema
(`tag` arrives with 2.32), and Nova rejects unknown keys in an entry, so the field cannot be passed loosely.

**Two things are still to be measured** in the #307 live run, using that nova-kog change's unmerged CI build:

- **(a)** a `networks: [{port: <id>}]` entry with no `uuid` is accepted and the server attaches to that port, with a plain
  `{uuid}` entry as the control.
- **(b)** what a server-level `security_groups` does alongside a pre-existing port: applied, ignored or refused. The expectation
  is that security groups belong on the port, but that is a belief and not a reading. The answer may depend on the deployment's
  port-security setting and firewall driver, so the result is recorded with those facts and names the cloud and the run it came
  from. It is not generalized to "Nova".

## 4. Other dependencies

| Dependency | Version | For |
|---|---|---|
| neutron-kog | 0.2.1 | `provider:*` and `router:external` on `NeutronNetwork`, and the subnet's gateway and pools. P0's render refuses a cluster whose CRDs lack these fields. |
| oasgen-provider | the first release after 1.0.0 that carries #960 (1.0.1 was retracted) | oasgen-provider#960: the update body is built from the whole `spec.network`. |
| nova-kog | 0.1.13 | `networks[].port` (section 3). |

**Known limit until the first oasgen-provider release after 1.0.0 that carries #960 (1.0.1 was retracted):** a VLAN or tunnel network's `segmentationId` must not be edited after creation. The
controller sends it on every update and neutron refuses it. A flat network is not affected. The #960 fix stays on oasgen-provider's
main until that release. The live run measures this on 1.0.0, then again after rolling to that release on the same cluster:

1. **Before the two arms,** run oasgen's `prune-census` (`go/rest-dynamic-controller/cmd/prune-census`, from main) on neutron-kog's
   OAS, with the generated CRD as `--input`. It lists every nested field the prune drops, so a field this plan relies on being
   sent, besides the three known ones (`provider:network_type`, `provider:physical_network`, `provider:segmentation_id`), shows up.
2. **Pin the "before" arm explicitly.** Install oasgen-provider 1.0.0 by version for it. The #308 cluster ran 0.80.0, from the
   installer's pin, not 1.0.0.
3. **The census, as run:** at oasgen main e54f385, with the four KOGs' CRDs rendered offline, only `NeutronNetwork` drops fields
   among them: the three `provider:*` leaves. `network` keeps its other properties, so it is never sent as `{}`.
4. **Before the roll,** re-run `git diff <candidate-tag>..main --stat -- go/oasgen-provider`. The census's CRD input is valid only
   while the generator is unchanged.
5. **The two arms:** a flat control, and a vxlan network with an explicit `segmentation_id`, each given a description-only edit.

## 5. The live-run recipe

A test-environment recipe, not part of the blueprint. It runs on managed Kubernetes, where the nodes have no layer-2 segment to
share, so it builds one.

- **The external endpoint host** (a VM outside the cluster; not a router: no IP forwarding, no NAT): a Linux bridge `br-ext`
  (`172.24.4.1/24`) with one VXLAN per network node (VNI 4200+i). Every probe (ping and SSH to the floating IP, the SNAT check)
  starts or ends on the host itself, so nothing routes through it. The VXLANs use UDP 4790, not 4789: OVS's own vxlan
  tunnel binds 4789 on the same hosts. A collision on 4789 is expected, but it is measured by a one-shot REPORT probe in the run,
  not assumed.
- **On the network nodes:** a host-prep DaemonSet creates `vxlan-ext` (no IP, MTU 1410), and the umbrella sets
  `external.uplinks.byLabel` with key `openstack-network-node`, value `enabled`, interface `vxlan-ext`. Not `default`: with it
  the OVS init would refuse every node that lacks the link (compute, non-network control), and `byLabel` is the production shape,
  a dedicated NIC on the network nodes only:

  ```yaml
  external:
    uplinks:
      byLabel:
        - key: openstack-network-node
          value: enabled
          interface: vxlan-ext
  ```

  A UDP 4790 firewall rule allows the tunnels.
- **CI's external range** is `172.24.4.0/24`. Production ranges are always operator-supplied.
- **Hygiene:** per-run names, teardown with a leak check, and acmp notified.
- **What it proves:** real ARP on the external network, the uplink code path a dedicated NIC uses, floating-IP DNAT, router SNAT
  and security groups, and reachability from outside the cluster.
- **What it does not prove:** a physical NIC or a switch VLAN (P3).
- **Acceptance and negatives:** as the P1 row of section 1.

## 6. Resolved: upgrade behaviour of the label move

From this change, neutron's L3, DHCP, metadata and netns-cleanup agents schedule on `openstack-network-node`. On an existing
install whose nodes are not relabelled, `osh.requireNodeLabels` fails the render on upgrade. What core-provider does then was an
open question, now answered by its owner from source at 2.13.139 (tag 83fb858). This is read from source, not measured:

- the chart-inspector dry run (`composition.go:521`, `applyDerivedRBAC`) refuses the render (`chartresolved.go:87-91`,
  `TemplateRefused`) before any helm upgrade;
- `Observe` stops (`composition.go:525-526`), so revision N stays deployed with its resources untouched;
- Ready goes False/Unavailable with the chart's message and retries with backoff, clearing once the nodes are labelled;
- uninstall happens only in `Delete` (`composition.go:1876`);
- these files have 0 changed lines from 2.13.135 to 2.13.139.

So during the label gap the old agents keep running on their current nodes, and the composition reports Ready=False naming the
missing label. That is the intended loud failure, so the `fail` stays: gating the agents on the label instead would give
DaemonSets with zero pods and no signal. The chart's older comments that say a release that stops rendering gets uninstalled
(#68) are not changed here; #498 corrects them.
