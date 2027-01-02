<p align="center">
  <img src="docs/krateo-loves-openstack.png" alt="Krateo loves OpenStack" width="720"/>
</p>

# Krateo Blueprints — OpenStack

## What is this

A set of [Krateo](https://krateo.io) blueprints that install OpenStack on Kubernetes using
the upstream [OpenStack-Helm](https://opendev.org/openstack/openstack-helm) charts.
**OpenStack-Helm ships one Helm chart per service**, so this repo provides **one blueprint
per chart** — each a `CompositionDefinition` whose Compositions install that single
component. "One OpenStack installation" is a *set* of Compositions deployed into one
namespace.

Every cross-component reference is *static configuration* (a fixed in-cluster Service DNS
name plus shared static passwords) and ordering is automatic across compositions (each
pod/job gates on its dependencies via `kubernetes-entrypoint` init-containers that wait on
Services/Jobs *by name*). So separate blueprints are correct — see
[docs/overview.md](docs/overview.md) for the full rationale.

There is a real **ordering** dependency (Keystone must be Ready before Glance/Nova/Neutron
register), and creating all Compositions at once races. So on top of the per-component
blueprints there is an **orchestrator umbrella** blueprint (`blueprints/openstack`, Kind
`Openstack`): one `Openstack` Composition registers every component `CompositionDefinition`,
then emits each component `Composition` only once its CRD exists **and** its dependency
Compositions report `Ready=True` (Helm `lookup`, re-evaluated every reconcile). One
`Openstack` Composition therefore rolls out a whole install in dependency order.

Each blueprint is **self-contained**: `blueprints/<c>/chart/` vendors the OpenStack-Helm
chart (plus `helm-toolkit`), pinned to release **2025.1 "Epoxy"** (`ubuntu_jammy` images),
with the Helm-hook job annotations stripped so Krateo's composition-dynamic-controller can
install them as plain, self-ordered resources. A curated `values.schema.json` drives each
Composition CRD.

**What's verified** (details in [docs/overview.md](docs/overview.md)):

- **Identity plane** — fully working on kind and on a managed cluster: MariaDB + Memcached + Keystone
  (+ Glance + Horizon); `openstack token issue` and the Horizon UI login both succeed.
- **Compute plane** — fully working on an amd64 cluster with the OVS kernel module (e.g.
  Ubuntu nodes): OVS datapath, Neutron (ML2/OVS, VXLAN), Nova, libvirt/QEMU; a CirrOS VM
  boots to `ACTIVE`. Not possible on kind/Apple-Silicon: use an amd64 cluster whose nodes load the OVS kernel
  module, from any provider.
- **Bare-metal plane (`ironic`)** — production-grade blueprint (ipmi/redfish, iPXE/TFTP/HTTP,
  conductor on `hostNetwork`); provisioning a real node needs real hardware. Pairs with the
  [`openstack-ironic-operator-kog`](https://github.com/krateo-blueprints/openstack-ironic-operator-kog)
  KOG operator.

## Install

### Recommended: one orchestrator Composition

```sh
# Every component chart pins its pods to a node label, and nothing in the charts creates those
# labels. It is NOT one label: how many you need depends on which components you select.
#
#   openstack-control-plane=enabled   32 of the 34 charts -- every API, database, queue,
#                                     scheduler and conductor. BOTH profiles need it.
#   openstack-compute-node=enabled    the hypervisor: nova-compute, libvirt, plus
#                                     ceilometer-compute and cyborg-agent.   | profile: full
#   openvswitch=enabled               the data plane: the openvswitch        | only
#                                     DaemonSet and neutron's ovs agent.     |
#   openstack-network-node=enabled    neutron's L3, DHCP and metadata agents |
#                                     and netns cleanup (#307), and octavia's|
#                                     worker and health-manager.             |
#
# profile: identity -- one label is enough:
kubectl label --overwrite nodes --all openstack-control-plane=enabled

# profile: full-strict -- all four: since #307 neutron's L3, DHCP and metadata agents are
# scheduled by openstack-network-node too. Asserted against the rendered charts by
# hack/validate-node-label-preconditions.py, so this stays true or CI says so.

# profile: full -- all four. The --all form below is the safe one, and if you separate the
# roles by labelling individual nodes, ONE PAIR IS NOT SEPARABLE:
#
#   EVERY node carrying openstack-network-node=enabled must ALSO carry openvswitch=enabled.
#
# Not a preference. neutron's dhcp, l3 and metadata agents are scheduled by
# openstack-network-node (by openstack-control-plane up to 0.3.75), and each one refuses to
# start until a neutron-ovs-agent pod is Ready ON ITS OWN NODE (kubernetes-entrypoint's
# requireSameNode). The ovs agent is scheduled by openvswitch. So a node with the first label
# and not the second runs three agents that wait forever for a pod that will never be scheduled
# beside them -- in Init:0/2, which is neither Pending nor CrashLoopBackOff, so a pod census
# shows "19 in Init" and names nothing, and neutron's Composition reports "3 of 73 managed
# children are not ready" indefinitely.
#
# Measured, with the old label: a 4-node GKE install of profile=full with
# openstack-control-plane on a 4-node default pool and openvswitch on a separate 2-node pool.
# DISJOINT -- so the requirement was unsatisfiable for all twelve agent pods, not merely some.
# hack/node-colocation.yaml declares the three pairs and hack/validate-same-node-colocation.py
# fails CI if a fourth appears undeclared.
#
# AND THE CONSEQUENCE IS ABOUT THE NODE IMAGE, NOT JUST THE LABELS: openvswitch needs the
# openvswitch kernel module, which Container-Optimized OS does not ship. So on GKE, every node
# you label openstack-network-node=enabled must be UBUNTU_CONTAINERD when neutron is selected.
# Putting openvswitch on a separate Ubuntu pool because COS cannot run it is a correct decision
# against an incomplete precondition -- which is exactly how that cluster came to be built.
#
# The L3 agents are the external network's gateways (README "External networks"): label the
# nodes that have the uplink NIC openstack-network-node=enabled, at least two once l3_ha is on.
#
# (The compute label is what decides which nodes run VMs, and it IS separable.)
kubectl label --overwrite nodes --all openstack-control-plane=enabled \
  openstack-compute-node=enabled openvswitch=enabled openstack-network-node=enabled

# The orchestrator CHECKS this for the components you selected, and refuses to render -- naming
# the label, the components that want it and this command, on the Composition's own status --
# when it can see the cluster's nodes and none of them carries one. It is a mechanism and not
# just this paragraph because it was just this paragraph: the line above has been in this README,
# with the scheduler's message quoted next to it, and a fresh GKE install still stalled with 5
# pods Pending, because the scheduler says
#
#   0/4 nodes are available: 4 node(s) didn't match Pod's node affinity/selector
#
# which names neither the label nor the chart that wants it. It was found by diffing a working
# cluster's node labels against the broken one's.
#
# Pending is the visible half. A DaemonSet whose nodeSelector matches no node creates NO POD AT
# ALL -- desiredNumberScheduled=0, nothing Pending, no event. A 4-node profile=full install whose
# nodes carried only openstack-control-plane ran 227 pods and had no nova-compute, no libvirt and
# no openvswitch: an OpenStack that could not boot an instance, reported by nothing.
#
# Clusters whose node labels you cannot change (generated nodes that carry only the standard
# kubernetes.io/os, kubernetes.io/arch and kubernetes.io/hostname labels) cannot carry
# openstack-control-plane=enabled, so do not label anything: name a label they already carry, in
# the Openstack resource's spec,
#
#   scheduling:
#     controlPlaneNodeLabel:
#       key: kubernetes.io/os
#       value: linux
#
# and every control-plane pod selects that label, and the check above wants it, instead. Only
# the control-plane label moves: the compute, openvswitch and network-node labels are still the
# ones above. docs/configuration.md "scheduling.controlPlaneNodeLabel" has the details.

# Krateo's core-provider installs the blueprints. A cluster made by Krateo's installer has it already; on any other
# cluster, install the version this release was run on.
kubectl -n krateo-system get deployment core-provider || for c in core-provider-crds core-provider; do
  helm upgrade --install $c oci://ghcr.io/krateo-platformops/charts/$c --version 2.13.194 \
    --namespace krateo-system --create-namespace --wait || break; done

# External Secrets Operator generates every install's credentials, so they are the install's own
# instead of OpenStack-Helm's published defaults (#228; the Keystone admin password first, the
# others follow). From 0.3.52 the orchestrator REFUSES to render without ESO's CRDs, and says so on
# its status; installing it for an earlier release is harmless.
helm upgrade --install external-secrets external-secrets \
  --repo https://charts.external-secrets.io --version 2.14.0 \
  --namespace external-secrets --create-namespace --set installCRDs=true --wait

# Register only the orchestrator blueprint...
# Leave this line out if Krateo's installer (0.3.1056 or later) runs with features.openstack: it creates the namespace.
kubectl create namespace openstack-system
# The blueprint release this path has been verified against. Pinned, not `latest`, for
# the same reason core-provider is pinned below: `latest` is whatever was cut most
# recently, which is not the same as whatever works. 0.3.10 through 0.3.12 could not
# complete a fresh keystone install at all, and for the hours they were `latest` this
# document handed them to anyone who followed it. Bump this line when a newer release
# has actually been run through these steps.
#
# DO NOT USE 0.3.29, 0.3.30 or 0.3.31. Their umbrella emits at most ONE component and
# then reports Ready=True forever: a right-trim above the YAML document separator glued
# it onto the previous component, so any render carrying two or more components failed
# and the release froze at revision 1. Fixed in 0.3.32 (issue #152).
#
# DO NOT INSTALL OR UPGRADE TO 0.3.33 THROUGH 0.3.42. 0.3.33 prunes every component CR on
# upgrade (#166). 0.3.36 and 0.3.37 upgrade the umbrella but leave every component at its old
# version (#179). 0.3.38 through 0.3.40 cannot upgrade a Job whose template changed (#179).
# 0.3.41 and 0.3.42 leave a cinder whose install hooks wait for Ceph forever, silently (#204);
# the 0.3.42 release notes say how to recover an install that has it. 0.3.43 through 0.3.45
# publish broken Marketplace icons for 23 charts (#214); they install and run correctly.
#
# DO NOT INSTALL OR UPGRADE TO 0.3.65 (#228 slice 2b). Measured on GKE, upgrading from 0.3.64:
#   - watcher's decision engine crash-loops ("password is a required attribute"). watcher re-reads
#     its configuration without the drop-in directory that now holds its service password;
#   - ceilometer's upgrade never completes. Its db-sync Job does not mount that drop-in, so its
#     post-upgrade hook fails on every retry.
# The fix ships in 0.3.66. Stay on 0.3.64 until then.
#
# DO NOT INSTALL OR UPGRADE TO 0.3.66 either. Measured on GKE, upgrading from 0.3.64: barbican's db-sync Job
# crash-loops, so barbican never installs or upgrades. 0.3.66 passes --config-dir to every OpenStack program, and
# barbican-db-manage parses its own arguments, not oslo.config's, so it rejects that flag. Stay on 0.3.64; the fix
# ships in 0.3.67.
#
# DO NOT INSTALL OR UPGRADE TO 0.3.69 (#291). Measured on GKE, upgrading from 0.3.68: designate never
# becomes Ready. designate-worker's init container runs designate-manage without designate.conf.d, so it never
# reads the RabbitMQ connection 0.3.69 moved there and retries localhost forever. Stay on 0.3.68; the fix
# ships in 0.3.70.
#
# What 0.3.89 has actually been run through (2026-12-31), stated so you know what is NOT covered. It is 0.3.88 plus the fields
# that only the platform may set, images moved to the 2026-12-28 upstream builds, and an integration declaration that says
# only what the code does:
#   - on kind with core-provider 2.13.194: every repository check; the admission rule and the render checks, 53 cases. The API
#     server accepts the policy with no type-check warnings; it refused 2 seconds after the first install and at once after an
#     update or going back; during two updates of the policy a refusal asked throughout never passed;
#   - an update from 0.3.88 and back with 12 order shapes (every shape the child-sso-federation chart has written, and the
#     portal form): existing orders stay accepted, written back unchanged or with a harmless edit; 215 checks pass;
#   - NOT measured: the refusal through core-provider's own render, inside a customer's own platform (a virtual cluster per
#     customer), and the render checks against real orders.
#
# What 0.3.88 has actually been run through (2026-12-29), stated so you know what is NOT covered. It is 0.3.87 plus scripts
# that handle credentials with command tracing off, Horizon logging why a sign-in failed, and our own images rebuilt:
#   - a new installation through the blueprint path on kind with core-provider 2.13.194, on a test machine: 56 checks pass,
#     among them the Keystone user setup's log (the masked command, and no password) and a wrong Horizon password refused
#     and logged with its reason;
#   - NOT run at 0.3.88: the 36-component profile full, an update from 0.3.87, and inside a customer's own platform.
#
# What 0.3.87 has actually been run through (2026-12-26), stated so you know what is NOT covered. It is 0.3.86 plus the option
# orderLimits of openstack-capabilities (off by default) and the approval for the compute tier for full, full-strict and lists with Nova:
#   - on a real Kubernetes API server with core-provider 2.13.194: the option off and on, users with and without the additional right,
#     and the approval with each profile;
#   - NOT run at 0.3.87: inside a customer's own platform, and a new installation or update of OpenStack itself (unchanged from 0.3.86).
#
# What 0.3.86 has actually been run through (2026-12-26), stated so you know what is NOT covered. Its charts as the
# pre-release of its own change, on core-provider 2.13.194 and oasgen-provider 1.24.0, on Kubernetes 1.36 nodes that are
# containers of one machine with nested virtualization:
#   - profile: full-strict with the Ceph path and external networks, freshly installed: a server booted through nova-kog
#     0.1.17 with a Ceph volume attached, answered ping and ssh on a floating IP, and read back a marker written to the
#     volume; the same 14 further services did one real task each as at 0.3.85 below;
#   - the way from 0.3.85 to 0.3.86, back and again, with a server running: each move settled in 9 to 10 minutes,
#     MariaDB's server was replaced once per move and nothing else, the server answered all the time, and the APIs were
#     without an answer for 43 seconds at most;
#   - the crash test of the database settings (section "The database keeps its data through a crash of its node");
#   - NOT run at 0.3.86: publicEndpoints, several physical nodes, OIDC federation, console.requiresAcr.
#
# What 0.3.85 has actually been run through (2026-12-26), stated so you know what is NOT covered. Its charts as the pre-release
# of the same commit, on core-provider 2.13.194, on Kubernetes 1.36 nodes that are containers of one machine with nested
# virtualization:
#   - profile: full with the Ceph path and external networks, freshly installed: all 32 components Ready 23 min after the
#     apply. A server booted through nova-kog 0.1.17 with a Ceph volume attached, answered ping and ssh on a floating IP,
#     and read back a marker written to the volume. Every KOG resource of that test was deleted from Kubernetes and from
#     OpenStack;
#   - 14 further services did one real task each: Barbican, Heat, Designate, Mistral, Zaqar, Gnocchi, Aodh, Watcher, CloudKitty,
#     Masakari, Tacker, Cyborg, Freezer and Placement. Magnum, Trove and Blazar only answered; they need images or hosts
#     this machine does not have;
#   - the way from 0.3.84 to 0.3.85, back and again, with a server running and publicEndpoints off. Each move settled in 8 to
#     10 minutes. The server answered all the time and was not rebooted, the databases kept their pods, and the APIs were
#     without an answer for 6 seconds at most. 0.3.83 to 0.3.84 and back: 2026-12-26. 0.3.82 to 0.3.83 and back: 2026-12-25.
#     0.3.77 to 0.3.82 and back: 2026-12-24;
#   - publicEndpoints with profile: full-strict, in a new installation of its own: every routed service called from outside the
#     cluster through its public address (section "Verified on 26 December 2026");
#   - NOT run at 0.3.85: several physical nodes, OIDC federation, console.requiresAcr, turning publicEndpoints on for an
#     existing install. publicEndpoints cannot be installed at 0.3.84 or before (#596).
#
# What 0.3.76 has actually been run through (2026-12-16), stated so you know what is NOT covered. All on zonal GKE
# clusters of 3 x n2-standard-16 (control plane) and 1 x n2-standard-8 with nested virtualization (compute), node MTU
# 1460, with the pre-release 0.3.76-main.gef9350b, whose charts are identical to the tag's:
#   - profile: full with the Ceph path (#308) and external networks (#307), freshly installed on core-provider 2.13.175:
#     all 32 components Ready 33 min after the apply. A server booted through nova-kog with a Ceph volume attached,
#     answered ping and ssh on a floating IP, and read back a marker written to the volume. Every KOG resource was
#     deleted from Kubernetes and from OpenStack, the RBD images with them, and the uninstall left no Helm release and no
#     volume;
#   - the plain set of 31 components (no Ceph, so no cinder) freshly installed on core-provider 2.13.177: Ready 39 min
#     after the apply. The render was refused until the network nodes carried their label (the labelling block above);
#     the test labelled them by hand 11 min in, and the render proceeded within seconds. A server booted from an image
#     through nova-kog. No composition controller was denied by Kubernetes RBAC (74 logs read). The Keystone and Glance
#     KOG controllers were each denied once reading their placeholder token Secret, on their first reconcile, and every
#     resource then became Ready;
#   - 0.3.75 installed on core-provider 2.13.135, core-provider upgraded through 2.13.158 to 2.13.177, then 0.3.76 applied
#     over it: refused until the network nodes were labelled ("Upgrading to 0.3.76" below), then all 31 components and
#     the umbrella Ready 9 min later. A running server kept its Nova id, and the tenant network kept its MTU;
#   - NOT run at 0.3.76: profile: identity with OIDC federation on core-provider 2.13.177, an upgrade with the Ceph
#     path, a tenant in a virtual cluster, and a fresh install on a core-provider below 2.13.175.
#
# What 0.3.74 has actually been run through (2026-11-23), stated so you know what is NOT covered. All on 3-node GKE
# clusters (n2-standard-16, zonal, node MTU 1460), profile: full-strict, which is 31 components from 0.3.74 (manila is
# left out, #426):
#   - 0.3.74's tag commit freshly installed with these exact steps, as its pre-release (the published charts are
#     byte-identical to the tag's tree), on core-provider 2.13.111, with network.underlayMTU 1460: all 31 components and
#     the umbrella Ready 35 min after the apply, with no intervention. GKE resized the control plane mid-install; eight
#     composition controllers lost their leases and restarted, and no first install was interrupted. 242 pods, none
#     Pending; one container restarted (mariadb-controller, once). Every neutron agent and nova-compute ran on all 3
#     nodes with no MTU refusal, and neutron-server read 1460 for global_physnet_mtu and path_mtu. Every internal
#     catalog endpoint names an existing Service. No Keystone, MariaDB or RabbitMQ login was refused during the install.
#     Three services answered no valid request, or not all of them (#462, #463, below), although all 31 components read
#     Ready;
#   - the released 0.3.74 freshly installed the same way on core-provider 2.13.128: all 31 components and the umbrella
#     Ready 31 min after the apply, with no intervention and no container restarted (241 pods). The same checks passed.
#     GKE did not resize the control plane;
#   - the same again, with two first installs interrupted on purpose: tacker's and cyborg's composition controllers were
#     force-deleted while an install hook ran. 2.13.128 reinstalled each once (core-provider#629), every install hook
#     completed, and the 31 components and the umbrella were Ready 38 min after the apply. The databases were kept
#     (cyborg's with its drop hook enabled; an ordinary delete does drop it). Tacker's 3 volume claims were replaced by
#     new ones. GKE resized the control plane twice during cyborg's install. A tacker that had been deployed once was
#     then killed mid-upgrade: not reinstalled, its claims and data kept, its hooks run again;
#   - a fresh 0.3.71 install upgraded straight to 0.3.74 as "Upgrading an existing install" below and "neutron's underlay
#     MTU" describe (componentValues set before the upgrade), instrumented, on core-provider 2.13.111 only: 31 components
#     Ready 17 min after the upgrade started, with no intervention. It ran at 5bc3e765; the tag differs from it by one
#     image digest in libvirt's values that the default render does not use. manila was removed, with its Keystone
#     service, hook Jobs and 11 credentials (#444); the other 395 credential projections were byte-identical. keystone-api
#     did not restart for the deregistration. MariaDB and RabbitMQ restarted once each (84 s and 38 s). No login was
#     refused after the upgrade. Keystone, MariaDB and RabbitMQ accepted the generated passwords (33, 24 and 16 users)
#     and rejected every published one, and no published default remained in the 580 Secrets and ConfigMaps scanned.
#     Keystone's token API failed 10 of 90 samples around the MariaDB restart (2 min), and the other APIs 0 to 2 of 80
#     during their rollouts (#286); cyborg-conductor crashed once while placement restarted, and recovered;
#   - NOT run at 0.3.74: an upgrade on core-provider 2.13.128, profile: identity, OIDC federation, the Ceph path (#308),
#     and the recovery of a component that reads HooksMayNotHaveRun (its steps a and c ran on healthy components).
# Earlier releases, the same way:
#   - 0.3.71 freshly installed with these exact steps, profile: full-strict, on a 3-node GKE cluster
#     (n2-standard-16, core-provider 2.13.107): all 32 components and the umbrella Ready 35 min after the
#     apply, with no intervention, although GKE resized the cluster's control plane mid-install (the
#     API server refused connections and every composition controller restarted; none was in a first
#     install at that moment). 253 pods, none Pending; containers restarted: mariadb-controller 3 times
#     (that API outage) and manila-bootstrap 7 times until nova-api was up (#299). Keystone rejects
#     every published password (51 users) and accepts the 34 generated ones; MariaDB accepts each of
#     the 25 per-service users with its generated password and refuses the published one, and counted
#     0 access-denied through the whole install; RabbitMQ accepts each of the 17 per-service users with
#     its generated password and refuses the published one. No published default remains in any of the
#     562 Secrets and ConfigMaps scanned (identity, MariaDB, RabbitMQ administrator and per-service).
#     glance holds exactly one copy of each bootstrap image, and its new image store requests 10 GiB;
#   - a fresh 0.3.68 install upgraded straight to 0.3.71 as "Upgrading an existing install" below
#     describes, instrumented (#228, #295): 32 components Ready 18 min after the upgrade started. No
#     failed Keystone login and no MariaDB access-denied after the upgrade. Each per-service RabbitMQ
#     user's password moves once, at this upgrade: every refusal came from a pod still holding the old
#     password before its component's final rabbit-init, or from a pod of the previous version. The
#     existing 2 GiB image store kept its size, with one copy of each image. A composition controller
#     killed mid-upgrade (SIGKILL inside horizon's db-sync hook) had its operation recovered within 1 s
#     of its restart. APIs failed 1-3 times each during their rollouts (#286). Its 0.3.68 base needed
#     one human step: GKE resized the control plane while cyborg was in its first install, and
#     core-provider 2.13.107 left cyborg deployed with its install hooks never run; deleting that
#     component's Composition recovered it in 4 min (core-provider#563, fixed in 2.13.108; #297);
#   - 0.3.68 freshly installed with these exact steps (External Secrets Operator 2.14.0 included),
#     profile: full-strict, on a 3-node GKE cluster (n2-standard-16, core-provider 2.13.106): all 32
#     components Ready 26 min after the apply, the umbrella 28 min; 254 pods, none Pending, and no
#     container restarted, during the install or in a 10-minute window after it (612 containers).
#     Keystone accepts every generated password and rejects OpenStack-Helm's published ones: the admin,
#     and all 34 service and test users the profile creates (the other 17 the charts can create are
#     absent, as their modes are off). MariaDB accepts each of the 25 per-service users the profile
#     creates with its generated password and refuses the published one (ERROR 1045); its access-denied
#     counter stayed at 0 through the whole install. nova's cell mappings hold URL templates, not
#     passwords; neutron's agents (15 pods) run with no database password; keystone-api reads its
#     database drop-in under Apache. Every ks-user and db-init Job succeeded. No published identity,
#     MariaDB or RabbitMQ-administrator password remains in any rendered Secret or ConfigMap (the
#     per-service RabbitMQ users are still published: 0.3.69);
#   - a fresh 0.3.67 install upgraded straight to 0.3.68, instrumented (#228): 32 components Ready 21 min
#     after the upgrade started. No failed Keystone login. Each per-service MariaDB user's password moves
#     once, at this upgrade: 24 connections were refused in all, every one by a pod still holding the old
#     password before it was replaced, the longest window gnocchi's (about 3 min, as it rolls out twice,
#     #277); none after the last replacement. The same user, database and leak checks as above. A
#     composition controller killed mid-upgrade (SIGKILL inside skyline's db-sync hook) had its operation
#     recovered 4 s after it restarted (core-provider #541, 2.13.106). API availability WAS measured:
#     keystone's token API failed for about 1-2 min twice, and placement, orchestration, metric and
#     workflow 1-3 times each, as each API runs one replica and its rollout drops it (#286);
#   - a fresh 0.3.51 install upgraded straight to 0.3.53 (the rotating upgrade): the admin
#     password moved off the published default, the admin user is exempt from failed-login lockout
#     (#252), and openstack-keystone-operator-kog 0.4.1 picked up the new password without a
#     restart and without a failed token request; a 0.3.53 install bumped to 0.3.54 was Ready in
#     4 min with no long pending upgrade (core-provider 2.13.94);
#   - a fresh 0.3.50 install upgraded to 0.3.51 as "Upgrading an existing install" below
#     describes, with no change to the Openstack: all 32 components at 0.3.51 5 min after the
#     apply, never fewer than 32 Ready during it; the previous version stopped being served 5 min
#     later. A Horizon user whose catalog has no compute lands on the Identity dashboard, not on
#     403 (#247);
#   - an identity-profile 0.3.49 install upgraded to 0.3.50 with no values change: every
#     component converged to the new version in 2.5 min (#233, core-provider 2.13.87); Keystone
#     WebSSO through an in-cluster Keycloak (keystone-oidc 2026.1): login, a federated user mapped
#     to its tenant project, and a Keycloak logout ending the Horizon session and revoking the
#     Keystone token the browser carried (#246);
#   - an upgrade of a 0.3.34 install to 0.3.42 with hack/migrate-to-pvc.py, then on to 0.3.43:
#     MariaDB and RabbitMQ data intact across the upgrade, a node move and a RabbitMQ outage,
#     and a designate zone round-trip through PowerDNS (#179, #204).
# Known, measured, not yet fixed:
#   - a component can read Ready while a pod of it crash-loops (#231);
#   - every API runs one replica, so an upgrade or config change drops it for 1-2 min (#286);
#   - READY IS NOT WORKING for three services (#459): trove answers 500 to an instance list (#462), and masakari and
#     cloudkitty fail every request that carries a valid token (#463). 18 other services answered 200 to a list request
#     with the admin token; heat's CloudFormation API was not tried with a signed request. Earlier READMEs also named
#     blazar, freezer and magnum: those errors were the probe's own malformed requests;
#   - with publicEndpoints off, no public catalog endpoint is served (#451): use the internal interface
#     (--os-interface internal);
#   - any change to MariaDB's or RabbitMQ's credential ExternalSecret manifests restarts them, data or not (#449);
#   - if the API server goes away while a component is in its FIRST install (e.g. a managed control
#     plane resizing), its install hooks may never run and its pods wait forever. core-provider up to 2.13.107 does not
#     say so: delete that component's Composition, and the umbrella re-creates it (core-provider#563). 2.13.108 to
#     2.13.127 mark it Ready=False/HooksMayNotHaveRun (seen on a fresh 0.3.74 pre-release, 2.13.111, #297): see
#     "A component reads Ready=False/HooksMayNotHaveRun" below. 2.13.128 reinstalls it by itself (core-provider#629;
#     exercised above). The reinstall replaces the component's volume claims.
#   - cinder needs a block-storage backend: a Ceph cluster, through storage.backend ceph-rook or
#     ceph-external ("Storage: consuming a Ceph cluster" below; the Ceph path is not yet verified on a
#     live cluster, #308). With the default none, full-strict leaves it out, and selected anyway
#     (profile: full, or enabled:) its Composition reports "cinder needs a volume backend, and
#     storage.backend is none (#196)" instead of waiting in Init (see the full-strict section).
# NOT verified at this
# version: the 36-component profile: full, kind, a VNC console in a browser, and the
# per-component path further down.

BP_VERSION=0.3.89

kubectl apply -f https://github.com/krateo-blueprints/krateo-openstack-blueprint/releases/download/${BP_VERSION}/compositiondefinition-openstack.yaml

# The orchestrator checks node labels on EVERY render, with nothing to apply for it. Every component
# pins its pods to a node label that nothing in the charts creates (the label table
# above), and it refuses to install a component whose label no node carries. It needs
# core-provider 2.13.0 or later: from then on core-provider derives the controller's role from the
# requests the chart makes while rendering, the node list included, so the controller may read
# nodes without a grant from you. On an older core-provider the node read is refused and the
# render is refused with "the cluster returned no nodes to the node-label check", so upgrade core-provider first. What the check wants on this cluster:
#
#   kubectl -n openstack get cm openstack-node-label-preconditions -o yaml

# The capability roles (openstack-view, -provision, -decommission, -compute-tier-guard), the
# compute-tier admission guard, and the grant that makes the 37 CompositionDefinitions visible on
# the portal's Blueprints page (a Role and RoleBinding in `openstack-system` giving `list
# compositiondefinitions` to the groups `admins` and `devs`, the portal's default
# `blueprints-page.readerGroups`; set `portalVisibility.groups` if your portal overrides that
# value, `portalVisibility.enabled=false` to opt out). The grant was a separate
# `portal-visibility-rbac.yaml` you applied by hand; it is now part of this chart. Once per cluster, and BEFORE the first Openstack instance: the
# provision role is what lets a non-admin create that instance, and the guard has to exist to
# see that create. Published from 0.3.48 on; up to 0.3.47 the instance's own release rendered
# them, so with an older BP_VERSION skip this. Needs helm 3.17 or later for --take-ownership,
# which is what moves the objects over from a 0.3.47 install without removing them (see
# "Capability roles and guards" below). The capability set is defined by this chart alone, so
# there is nothing to pass here for it; see "Capability roles and guards" below.
helm upgrade --install openstack-capabilities \
  oci://ghcr.io/krateo-blueprints/charts/openstack-capabilities --version ${BP_VERSION} \
  --namespace openstack-system --take-ownership

# Wait until the API server ACCEPTS this Composition, then apply it. core-provider creates the
# Openstack kind from the CompositionDefinition a few seconds later (28 s on a fresh GKE cluster),
# and applying before that fails with `ServiceUnavailable ... Kind=Openstack not found`. A server
# dry-run of the exact file is the test: it goes through the same handler, admission and schema as
# the apply. Discovery is not enough -- on a fresh cluster it listed the kind about a second before
# the API server would serve it, and that apply got the same 503 (#244). `kubectl wait` on the
# CompositionDefinition is version-blind: during an upgrade the previous version is still served.
# ...then one Composition rolls out a whole install in dependency order.
#
# NODES WITH AN MTU BELOW 1500 (GKE's are 1460), with any profile that runs neutron: download the example, set
# `network.underlayMTU` in it to the nodes' MTU, and set OS to your copy. From 0.3.74 the OVS agent refuses to start
# without it (see "neutron's underlay MTU"). The published example is profile: identity, which runs no neutron.
kubectl create namespace openstack
OS=https://github.com/krateo-blueprints/krateo-openstack-blueprint/releases/download/${BP_VERSION}/example-openstack.yaml
i=0; until kubectl apply --dry-run=server -f "$OS" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -lt 60 ] || { echo "the API server has not accepted $OS after 5 min:"; kubectl apply --dry-run=server -f "$OS"; break; }; sleep 5; done
kubectl apply -f "$OS"
```

`profile: identity` brings up MariaDB+Memcached+Keystone+Glance+Horizon; `profile: full`
brings up **all 34 components** (needs a large amd64 cluster — see [`quickstart-compute.md`](quickstart-compute.md)).
Magnum is not part of this release: its OpenStack 2026.2 image cannot create a cluster. An order that lists it is refused, and it
returns once it has created a cluster in a test.
Blazar is not part of this release either: its reservations are not enforced, and the end of one deletes the servers on the
reserved host (["Blazar: not part of this release"](#blazar-not-part-of-this-release)).
The profiles `full` and `full-strict`, and component lists that include Nova, need the compute-tier approval: see
["The compute tier needs an approval"](#the-compute-tier-needs-an-approval).

#### `profile: full-strict` — full, minus what needs provisioning you must do yourself

> **cinder now refuses to render without a block-storage backend (#196).** The Openstack
> Composition has a `storage.backend` (default `none`), and the umbrella passes it to cinder.
> With `none`, `full-strict` leaves cinder out, and a cinder selected anyway — `profile: full`, or
> `enabled:` — does not install: its Composition reports *cinder needs a volume backend, and
> storage.backend is none (#196)* instead of `cinder-volume` sitting in `Init` on `ceph-etc`.
> `full` itself is unchanged and still selects cinder, so a `full` install shows that one
> component failed rather than stuck. With a Ceph backend, `ceph-rook` or `ceph-external`, cinder
> installs (see "Storage: consuming a Ceph cluster"). Installs that provisioned Ceph by hand for the
> old `rbd1` precondition lose that path on purpose: it handed OpenStack the Ceph `client.admin`
> key, which #308 rules out. `componentValues.cinder.krateo.storageBackend` is refused:
> `storage.backend` is the one place that says which backend the install has. A standalone
> `Cinder` Composition must choose its own `krateo.storageBackend` (see "Upgrading: a standalone
> Cinder Composition must choose its storage backend").

> **manila now needs a share backend, and `full-strict` leaves it out (#426).** Upstream's
> default share backend, `generic`, never started here: its service-instance helper runs `ip`,
> which no airshipit manila image ships (measured on the images 0.3.23, 0.3.73 and 0.3.74 ran),
> and it needs Cinder volumes on Nova service instances. Until 0.3.74 nothing probed
> `manila-share`, so it reported `Ready` while its service thread had died at start; 0.3.74's
> readiness probe reports it truthfully, so an install that selects manila never reaches `Ready`.
> manila's umbrella entry now requires `shared-filesystem`, which nothing provides yet (CephFS
> comes with #308), so `full-strict` leaves it out. A manila selected anyway — `profile: full`,
> or `enabled:` — does not install: its Composition reports *manila needs a share backend, and
> none is configured (#426)*. To run manila with a backend of your own, set
> `componentValues.manila.krateo.shareBackend: unmanaged` and configure the backend under
> `componentValues.manila.conf.manila`; the generic driver is refused there too.

> **Upgrading an existing `full-strict` install to 0.3.74 or later uninstalls its `manila`
> Composition.** That manila never served a share (see the notice above).

> **Upgrading an existing `full-strict` install to 0.3.43 or later uninstalls its `cinder`
> Composition.** From 0.3.43 `cinder` is one of the components `full-strict` leaves out, because
> its only shipped volume backend is Ceph and nothing provides a Ceph cluster (#196). On a
> default install that cinder never worked: `cinder-volume` never started, and from 0.3.41 its
> `storage-init` hook held the release in `pending-install`. Measured on #179 and on a cold
> install (#204). Up to the #196 fix, an install that had provisioned Ceph could keep cinder with
> `profile: full` or `enabled:`; that path is now closed (see the notice above).

Five components — `cinder`, `ironic`, `manila`, `octavia` and `swift` — each require infrastructure
that no Kubernetes cluster provides and that this blueprint does not create, listed as a capability
under `components[].requires` in the umbrella (`block-storage`, `pxe-interface`,
`shared-filesystem`, `lb-mgmt-net`, `rwx-storage-class`). They are in `profile: full`, and they
stay there. `profile: full-strict` is the same set **minus each one whose capability the install
does not provide**. Only `block-storage` can be provided today, by `storage.backend`; with the
default `none` that is all five:

```yaml
spec:
  profile: full-strict   # 29 components, none of which needs provisioning you must do yourself
```

It needs all four node labels, like `profile: full`: neutron's L3, DHCP and metadata agents are scheduled by
`openstack-network-node` (see the labelling block above).

| component | needs | symptom when it is absent |
|---|---|---|
| `cinder` | `block-storage`: a `storage.backend` other than `none` — a Ceph cluster, consumed as "Storage: consuming a Ceph cluster" describes | its Composition reports the render error *cinder needs a volume backend, and storage.backend is none (#196)*. Before the fix: `cinder-storage-init` and `cinder-volume` stayed in `Init` on `FailedMount` for `ceph-etc` |
| `ironic` | an interface named `ironic-pxe` on each conductor node — the bare-metal provisioning NIC | `ironic-conductor-init` exits 1 with `Could not find IP for pxe to bind to`; the pod sits in `Init:CrashLoopBackOff` |
| `manila` | `shared-filesystem`: a share backend that runs on the airshipit image. None is provided yet (CephFS comes with #308); `componentValues.manila.krateo.shareBackend: unmanaged` with your own backend under `conf.manila` | its Composition reports the render error *manila needs a share backend, and none is configured (#426)*. Before the fix: `manila-share` stayed `Running` with its service thread dead on `FileNotFoundError: 'ip'`, and from 0.3.74 its probe reported *no ESTABLISHED connection to RabbitMQ* |
| `octavia` | `lb-mgmt-net` plus a Neutron port per node, named `octavia-{worker,health-manager}-port-<hostname>`. That is enough to start, not for a load balancer that carries traffic: see "Octavia: what a load balancer needs" | the `get-port` init containers log `No Port found for octavia-worker-port-…` and never finish |
| `swift` | a StorageClass offering `ReadWriteMany`, named in `ring.shared_storage.storageClassName`; the chart refuses to render without it. And a label that matches exactly one storage node: see "swift needs exactly one storage node" | `swift-ring-builder` and `swift-storage` stay `Pending`, `swift-proxy` stays in `Init` |

**Why the choice is yours and not ours.** Measured on a 4-node GKE install of `profile: full`:
six pods at 14 restarts in `Init` plus four `Pending`, none of which could ever become `Ready` on
that cluster. `Init:` is neither `Pending` nor `CrashLoopBackOff`, so a pod census reports
`21 in Init` and names nothing — the state is invisible to exactly the command an operator runs
first. That is the case `full-strict` exists for.

But on a cluster where Ceph, the PXE NIC, `lb-mgmt-net` and an RWX StorageClass *are* present,
those same components install and their APIs answer (a load balancer needs more than that, see "Octavia: what a load
balancer needs"), and dropping them out of `profile: full` would take
components away from an install that has them — a behaviour change arriving through a version
bump, which is the one thing a blueprint must not do. So `full` keeps all 34 and `full-strict` is
the opt-in. (cinder joined the list in 0.3.43, which is why the notice above names the one
behaviour change `full-strict` itself carries: a cinder that could not start is removed.)

An entry in that list is a statement about today and not a verdict, and designate is the proof:
it was flagged here until [#165](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/165)
shipped a `powerdns` blueprint. designate's pool declares a `pdns4` target and reaches it at
Service `powerdns`; nothing created that Service, so `${POWERDNS_SERVICE_HOST}` was never
injected and `designate-manage pool update` died on `` Field `host' cannot be None ``. The fix
was to deploy the thing it needs rather than to document the need, and `full-strict` went up by
two — designate back in, and powerdns itself.

`hack/provisioning-preconditions.yaml` carries each one with its capability and a command you can
run to check it, and `hack/validate-provisioning-preconditions.py` asserts **both** halves by
rendering the chart: every such component is still selected by `full`, none is selected by
`full-strict` with `storage.backend: none`, and each declares what it needs, its symptom and that
check. As a positive control it renders `full-strict` with every other backend too, which must add
cinder and nothing else. `hack/validate-storage-backend.py` asserts the value reaches cinder alone
and that cinder refuses without a backend. Neither profile can drift from the other
silently, and a precondition cannot describe a component that no profile distinguishes.

To take just one of them on top of `full-strict` — say you have the RWX StorageClass but no PXE
NIC — name it in `enabled:`, which overrides `profile` and resolves its dependency closure:

```yaml
enabled:
  - swift
```

#### Monitoring: recommended when alert-provider is installed

Add `monitoring.enabled: true` to the `Openstack` spec above. It is off unless you ask, and the umbrella refuses it on
a cluster without alert-provider's CRDs. See "Monitoring" below.

#### The install unlocks over several reconciles, and that is normal

The orchestrator emits a component's Composition only once its CRD exists *and* its dependencies
report `Ready`. Both conditions are evaluated with Helm `lookup` at render time, so the **first**
render emits no component Compositions at all — the CompositionDefinitions in that same pass are
what create the CRDs. Later passes unlock mariadb and memcached, then keystone, then glance and
horizon.

On the path above that happens by itself: the orchestrator is a Composition, so Krateo's
composition-dynamic-controller re-reconciles it on its own interval and each pass unlocks the
next level with nobody re-running anything. Seeing fewer components than the profile lists for
the first minutes is the gate working, not a stall.

If instead you install the umbrella chart **directly with helm**, nothing re-renders it, so you
have to drive the passes yourself with repeated `helm upgrade` until the set stops growing. That
route works and needs the manual passes; the route above needs none. Worth knowing before
concluding the gate is broken — someone on the Krateo path re-running upgrades is doing
unnecessary work, and someone on the helm path who expects one shot will stop at zero
components.

### Or drive the per-component blueprints directly

Each release also has a `compositiondefinition-<component>.yaml` per component, plus `example-01-identity.yaml` and
`example-02-compute.yaml` with one Composition per component. They install the same charts without the orchestrator, so nothing
checks the node labels for you: a component that no node can run goes Pending, or, for a DaemonSet, has no pod and no error.
This path was last run at 0.3.32. Use the orchestrator with `spec.enabled` to install only some components.

Full install paths and how to access OpenStack/Horizon: [docs/usage.md](docs/usage.md).

## Storage: consuming a Ceph cluster

cinder's volumes — and, if you choose, glance's images — live in Ceph (#308). The blueprint consumes **any** Ceph
the same way and never holds the Ceph `client.admin` key: the cluster's side creates the users, their caps and the
pools, and mints the keys; the umbrella **copies** each key and the monitor addresses into its namespace with
External Secrets Operator, and the charts project the copies. Nothing here depends on a cloud provider.

```yaml
spec:
  profile: full-strict          # now includes cinder
  storage:
    backend: ceph-rook          # or ceph-external
    ceph:
      sourceNamespace: rook-ceph
      glanceStore: rbd          # optional: images in Ceph too (default pvc)
```

**Choose the backend before you install.** Changing `storage.backend` on a running install, for example from `none` to
`ceph-rook`, isn't tested and isn't supported (#517). It would add cinder and change the configuration of nova and libvirt
(and glance's image store, with `glanceStore: rbd`) under running VMs. Upgrading an install that already has a backend is fine.

**What must exist on Ceph's side** (with Rook: a `CephBlockPool` per pool and a `CephClient` per user; otherwise the
Ceph admin), with the names in `storage.ceph` (defaults shown):

- pools `cinder.volumes` (and `glance.images` for `glanceStore: rbd`);
- `client.cinder` with `mon 'profile rbd'`, `osd 'profile rbd pool=cinder.volumes, profile rbd-read-only pool=glance.images'`;
- `client.glance` with `mon 'profile rbd'`, `osd 'profile rbd pool=glance.images'` (only for `glanceStore: rbd`).

These are the caps the Ceph documentation gives for OpenStack (docs.ceph.com, "Block Devices and OpenStack"). The
blueprint checks, with each user's own key, that its pool exists and the user can use it: `cinder-storage-init`
fails with `client.cinder cannot list pool cinder.volumes` when either is missing.

**Where the keys come from:**

- `ceph-rook`: Rook keeps a CephClient's key in Secret `rook-ceph-client-<name>` (key `userKey`) and the monitors in
  `rook-ceph-config` (key `mon_host`), in the CephCluster's namespace (`storage.ceph.rook` if yours differ).
- `ceph-external`: the Ceph admin places each user's key and `mon_host` in Secrets and names them under
  `storage.ceph.keys.{cinder,glance,monHost}` (each `secret` and `key`); the umbrella refuses an empty one.

**The read grant.** The copies are read by the ServiceAccount `openstack-credentials-ceph-reader` in the Openstack
namespace. If the source Secrets are in that namespace, the umbrella grants it itself. If they are in another (Rook's),
that namespace's owner grants exactly those Secrets — for example:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: openstack-ceph-reader
  namespace: rook-ceph
rules:
  - apiGroups:
      - ""
    resources:
      - secrets
    resourceNames:
      - rook-ceph-client-cinder
      - rook-ceph-client-glance
      - rook-ceph-config
    verbs:
      - get
  - apiGroups:
      - authorization.k8s.io
    resources:
      - selfsubjectrulesreviews
    verbs:
      - create
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: openstack-ceph-reader
  namespace: rook-ceph
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: openstack-ceph-reader
subjects:
  - kind: ServiceAccount
    name: openstack-credentials-ceph-reader
    namespace: openstack
```

Without it, External Secrets Operator reports the copy store `openstack-credentials-ceph` not Ready, and the Openstack
Composition **refuses to render**, naming the namespace, the ServiceAccount and the exact Secrets to grant. A Ceph
consumer (cinder, libvirt, glance with `rbd`) is **created only once the copies of the keys it reads report Ready**:
until then it is listed in `openstack-install-pending`, like a dependency that is not Ready yet, and never starts on
a key nothing has copied. Check with
`kubectl get secretstore openstack-credentials-ceph` and
`kubectl get externalsecret openstack-credential-ceph-client-cinder openstack-credential-ceph-mon-host`.

**Rotation.** A key Ceph's side rotates (Rook's cephx rotation, or the Ceph admin) reaches the copies within 5 minutes,
then the projections. Each reader — `cinder-volume`, `glance-api`, `libvirt` — carries a checksum of the key it
mounts, so the next reconcile restarts it. A cephx user holds one key at a time, so a rotation interrupts that user
until its readers restart; libvirt defines its secret at start. What a running VM's open connection to an attached
volume does across a rotation is not measured yet (#308, live test L4): rotate in a maintenance window.

**Not covered yet:** nova's ephemeral disks stay on the hypervisor (Ceph-backed ephemeral disks are a later phase of
#308); and this path has been rendered and gated, not yet run on a live cluster.

**Moving an existing glance to `rbd`.** glance stops mounting its `glance-images` claim, so every image stored there
would become unreadable. While the claim exists, glance refuses to render until you set
`storage.ceph.glanceImagesMigrated: true`: first copy each image into the rbd store (with both stores enabled,
`glance image-import <id> --import-method copy-image --stores rbd`), or confirm there is nothing to keep. The claim
itself is kept (`keep_pvc`) until you delete it.

## swift needs a ReadWriteMany StorageClass

swift's ring is a shared volume across its pods, so its PVC asks for `ReadWriteMany`. A cluster's default class is
usually block storage, which **cannot do RWX at all**, and no class name exists on every cluster. So
`ring.shared_storage.storageClassName` has no default, and swift refuses to render without it, naming the key. Upstream's
default, `nfs-provisioner`, left the claim `Pending` on every cluster without a class of that name (42 failed attempts in
one measured install, four `swift-storage` pods never started).

So **before selecting swift, make sure the cluster has an RWX StorageClass, and name it**:

```yaml
spec:
  componentValues:
    swift:
      ring:
        shared_storage:
          storageClassName: <your-rwx-class>    # whatever your platform calls it
```

The chart checks that a name is given, not that the class exists or provides `ReadWriteMany`: a wrong name still leaves
the claim `Pending`, with an event on the PVC.

**Upgrading an install that already runs swift:** set `componentValues.swift.ring.shared_storage.storageClassName` to the
class its volume uses now (`nfs-provisioner` if you never set one) **before** you upgrade. Until it is set, swift stays at
its current release and reports the refusal.

**gnocchi no longer depends on this.** Its metric store briefly used swift for exactly the reason
swift looked attractive — it is a component this blueprint provides — and moved to redis once the
PVC proved unprovisionable here. If you select swift, you select it because you want object
storage.

### swift needs exactly one storage node

All of swift's data is on the devices of one node. By default `labels.storage` is `openstack-control-plane=enabled`, which
matches every control-plane node, so on a cluster with several of them give the node with the devices a label of its own:

```bash
kubectl label node <node> swift-storage=enabled
```

```yaml
spec:
  componentValues:
    swift:
      labels:
        storage:
          node_selector_key: swift-storage
          node_selector_value: enabled
```

- **A storage pod on any other node does not start**, and swift does not become Ready. The pod's init containers say why:
  `storage-init` when the node has no device, `ring-copy` when the rings name another node.
- **Several copies of an object** (`ring.replicas`) need as many devices in `ring.devices`. They are all on this node, so they protect
  against a broken disk and not against a broken node.
- **The node's address is in the rings.** The storage cannot move to another node, and the node must keep its address: otherwise
  `swift-ring-builder` refuses, and the rings stay as they are.
- **A device added to `ring.devices`** joins at the next upgrade. A device taken out of the list stays in the rings.
- `swift-proxy` runs on any node with `labels.api` and reads the rings from the shared volume.

### swift's hash path secrets

Swift mixes a secret prefix and suffix into the hash that decides where every account, container and object is stored. **They can
never change once something is stored: everything stored before would answer 404.** The umbrella generates both when swift is
selected, `openstack-credential-swift-hash-path-prefix` and `openstack-credential-swift-hash-path-suffix`, and swift reads them
from the Secret `swift-conf`. Nothing rotates them: `rotate` does not know them, and a hand edit is reported on
`status.credentialDrift` and reaches no running pod.

- **Keep a copy of both Secrets outside the cluster.** They survive an upgrade and the removal of the Openstack resource, but not
  the removal of the namespace, while the objects stay on the nodes' devices.
- **Keep a backup of Keystone's database too** ("Scheduled MariaDB backups"). Swift stores everything under the id of its project,
  and a new Keystone gives its projects new ids, so with the two Secrets alone nobody finds the objects again.
- To go on with devices that already hold data, set the two values they were written with, as
  `componentValues.swift.conf.swift.swift_hash_path_prefix` and `swift_hash_path_suffix`. A value set there wins. Anybody who can
  read the Openstack resource can read it.
- Each device keeps a fingerprint of its values in `.hash-path-id`. Swift's storage pods refuse to start on a device that holds
  data and whose fingerprint does not match or is missing, and then change nothing on any device of that node. A device without
  data, new or replaced, gets its fingerprint when all devices of the node passed.

## MariaDB and RabbitMQ need a default StorageClass

From 0.3.36 both keep their data on a PersistentVolumeClaim, so the cluster needs a default
StorageClass. Check with:

```bash
kubectl get storageclass
```

Without one the claims stay `Pending`, `mariadb-server-0` and `openstack-rabbitmq-0` stay `Pending`
with them, and nothing that depends on them starts. To use a named class, or more capacity, set it
before the first install, because Kubernetes refuses a later change to a StatefulSet's claims:

```yaml
spec:
  componentValues:
    mariadb:
      volume:
        class_name: my-class
        size: 20Gi
    rabbitmq:
      volume:
        class_name: my-class
```

The optional claims follow the same rule: MariaDB's backup (`volume.backup.class_name`) and cinder's backup and conversion
volumes (`backup.posix.volume.class_name`, `conversion.volume.class_name`) take the cluster's default class unless you name
one. All three are off by default. They used to name upstream's `general`. A claim's class cannot be changed, so an install
that has one of them with a class called `general` must set that name before it upgrades.

**Up to and including 0.3.35, both stored their data on the node**: MariaDB at `/tmp/mysql-data`
and RabbitMQ at `/var/lib/rabbitmq`. On those releases a pod that lands on another node does not
find its data. On kind, where a node's `/tmp` is tmpfs, a node restart destroyed every OpenStack
database and MariaDB never recovered ([#177](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/177)).

### Upgrading from 0.3.35 or earlier: migrate first

**Do not apply a 0.3.36-or-later `CompositionDefinition` to an existing install until both
components are migrated, and make that release 0.3.38 or later:** 0.3.36 and 0.3.37 upgrade the
umbrella but leave every component at its old version (see "Components follow the umbrella's
version" below, #179). That path has been run end to end on GKE, 0.3.34 to 0.3.42 and then 0.3.43, with the data intact (#179, #204). Kubernetes refuses to add claims to an existing StatefulSet. When that happens
the controller does not roll back: it patches the rest of the chart and keeps retrying the
StatefulSet, with `Ready=Unknown`. A Helm hook cannot do the move either, because the controller
runs hooks after it has applied the change. Measured with composition-dynamic-controller 2.13.71
and 2.13.72 on GKE.

So run `hack/migrate-to-pvc.py` on either side of the upgrade:

```bash
CTX=my-cluster-context     # always explicit; the script refuses to use the current context

for c in mariadb rabbitmq; do
  hack/migrate-to-pvc.py prepare --context "$CTX" --namespace openstack --component "$c"           # plan
  hack/migrate-to-pvc.py prepare --context "$CTX" --namespace openstack --component "$c" --apply
done

# now apply the CompositionDefinition of 0.3.38 or later, up to 0.3.89, as in "Install" above

for c in mariadb rabbitmq; do
  hack/migrate-to-pvc.py finish --context "$CTX" --namespace openstack --component "$c" --apply
done
```

`prepare` sets `krateo.io/paused` on the component's Composition and stops the StatefulSet. It
then checks that the node path really holds state, which means `grastate.dat` for MariaDB and
`mnesia` for RabbitMQ, and copies it into the claim the new StatefulSet will use. It compares file
counts and bytes, and only then deletes the old StatefulSet. `finish` checks that the
component's own `CompositionDefinition` now renders a chart that claims the volume (0.3.36 or
later, `claimsSince` in `hack/durable-state.yaml`), removes the pause, and waits for the pod to
be Ready on the claim. The node path is left in place, so delete it yourself once you are satisfied.

OpenStack is down from `prepare` until `finish` completes. `prepare` refuses, and leaves the
component paused at 0 replicas rather than half-migrated, when:

- the StatefulSet has more than one replica, because each pod's data is on a different node;
- the pod was never scheduled, so nothing says which node holds the data;
- the node path has no state in it. That is the #177 failure, where the data was already gone.
  Copying the empty directory would turn a crash loop into an empty database that looks
  healthy, so the install needs reinstalling instead.

`finish` refuses while the component's `compositiondefinition` `spec.chart.version` is still
older than 0.3.36. If it stays there after the new umbrella definition is applied, the new
release is 0.3.36 or 0.3.37, which never move any component (#179); apply 0.3.38 or later.

It does not read the Composition's `krateo.io/composition-version` label. On an umbrella install
that label alternates between the version the Composition was created at and the new one, about
once a minute, because two writers use two API versions (measured upgrading 0.3.34 to 0.3.38,
#179). A check on it passes or refuses depending on the second it runs.

CI runs the whole sequence against each released 0.3.35 chart with real data in it
(`hack/smoke-migrate-to-pvc.sh`). It also checks that an emptied node path is refused.

## The database keeps its data through a crash of its node

MariaDB runs as one server. From 0.3.86 it writes every commit to disk before it answers (`innodb_flush_log_at_trx_commit=1`) and
repairs a page that was only half written (`innodb_doublewrite=1`). Up to 0.3.85 it ran with OpenStack-Helm's values, `2` and `0`,
which rely on two further servers.

Measured on 26 December 2026 with MariaDB 11.4.8 on one machine, its disk state frozen under load as in a power cut:

| | 0.3.85 | 0.3.86 |
|---|---|---|
| power cuts that lost answered commits | 19 of 20, up to 4,315 commits each | 0 of 20 |
| starts again with a half written page | 1 of 5 | 5 of 5 |
| commits per second, 1 connection | about 6,300 | about 2,900 |
| commits per second, 8 connections | about 10,500 | about 8,500 |
| commits per second, 32 connections | about 11,300 | about 10,700 |

One write to that disk takes 0.4 ms. On a volume with slower writes each commit waits longer, so give MariaDB a StorageClass with fast
writes. This protects against a crash of the node, not against the loss of the volume: that takes a backup.

### Scheduled MariaDB backups

Off by default. To switch them on, set all of these on the `Openstack` object:

```yaml
componentValues:
  mariadb:
    conf:
      backup:
        enabled: true
    manifests:
      cron_job_mariadb_backup: true
      pvc_backup: true
```

`jobs.mariadb_backup.cron` is the schedule (default: daily at midnight). The archives are written to the claim
`mariadb-backup-data`, in the same cluster as the database, so they do not protect against the loss of the cluster.

The claim is created by the hook Job `mariadb-backup-setup`, outside the Helm release. So a claim that isn't bound doesn't stop
an install, and the claim with its archives stays when the component is removed. Delete it by hand when you no longer need it.

**The first backup.** The same hook Job starts the Job `mariadb-first-backup` and doesn't wait for it. As soon as the database
answers, it makes one backup, restores it into a throwaway server to check it, and so binds the claim on a
`WaitForFirstConsumer` StorageClass. A new server has nothing to back up, so the Job first creates the database
`krateo_backup_check`. **The install goes on whether this backup succeeds or not, so look at it:**

```bash
kubectl -n openstack get job mariadb-first-backup              # COMPLETIONS must become 1/1
kubectl -n openstack get pods -l application=mariadb-backup    # Pending: the claim; ImagePullBackOff: the image
kubectl -n openstack logs job/mariadb-first-backup -c mariadb-backup | grep run_backup
```

- No such Job: `kubectl -n openstack logs job/mariadb-backup-setup` says why. That Job gives up after about 5 minutes and still
  ends well, so that it stays below core-provider's limit of 15 minutes for a hook.
- A pod that can't start makes the Job fail after 6 hours, or after `jobs.mariadb_backup.activeDeadlineSeconds` if you set it.
- A failed first backup is tried again at the next upgrade, or when you change `rerunHooks.mariadb`.
- A claim with a wrong class: set `volume.backup.class_name`, delete the Job and the claim, then change `rerunHooks.mariadb`.
  **Delete the claim only while it is `Pending`:** a `Bound` one holds your backups.

**What counts as a backup.** An archive counts only when it has a `.passed` file next to it: it was restored into a throwaway
server. A run that ends without one fails, the first and the scheduled one alike, and its pod says `BACKUP FAILED`. An archive that
doesn't pass is moved to `quarantine/`, which keeps three. Of the archives that failed runs leave unchecked, only the newest whole
one is kept. Watch `.status.lastSuccessfulTime` of the CronJob `mariadb-backup`: a schedule that fails tells nobody by itself.

**What is deleted.** Archives older than `conf.backup.days_to_keep` days (3) go, but at least that many days with an archive stay, and
nothing goes while an archive is still unchecked. `0` keeps every archive. `1` is refused: the last checked backup would be deleted
before the new one is checked.

**Archives of an earlier database are set aside and never deleted.** The claim outlives the database. When a database that was
never backed up here finds archives in the claim, after a reinstall or after the loss of its volume, its first backup renames the
folder `archive` to `archive-before-<date>`, next to the new `archive`. These folders can fill the claim, so every run reports
how much they take and how full the volume is, in its log and in `kubectl -n openstack describe pod -l application=mariadb-backup`.
On a full volume the backup fails, with the same message. To see them, and to remove one that you **no longer need**, make the pod
`mariadb-restore` from the next section and run:

```bash
kubectl -n openstack exec mariadb-restore -c mariadb-backup -- sh -c 'du -sh /var/backup/db/*/mariadb/archive-before-*'
kubectl -n openstack exec mariadb-restore -c mariadb-backup -- sh -c 'rm -r /var/backup/db/openstack/mariadb/archive-before-20270101T000000Z'
```

`pvc_backup` does nothing without `cron_job_mariadb_backup`.

### Restore MariaDB from a backup

These steps have not been tried on a cluster yet.

First pause the schedule, or a backup that starts meanwhile saves a half restored database. Wait until no backup runs: the second
command must list no pod that is `Running` or `Pending`.

```bash
kubectl -n openstack patch cronjob mariadb-backup -p '{"spec":{"suspend":true}}'
kubectl -n openstack get pods -l application=mariadb-backup
```

Make a pod from the CronJob. It has the archives, the login and the restore script:

```bash
kubectl -n openstack get cronjob mariadb-backup -o json | jq '{
    apiVersion: "v1", kind: "Pod", metadata: {name: "mariadb-restore"},
    spec: (.spec.jobTemplate.spec.template.spec
      | .containers[0].command = ["sleep"] | .containers[0].args = ["infinity"])
  }' | kubectl -n openstack apply -f -
kubectl -n openstack wait --for=condition=Ready pod/mariadb-restore --timeout=10m
kubectl -n openstack exec mariadb-restore -c mariadb-backup -- sh -c 'ls /var/backup/db/*/mariadb/archive*'
```

Take an archive that has a `.passed` file. The restore script reads only the folder `archive`. If yours is in an
`archive-before-<date>` folder, link it there first (`cp` instead of `ln` if the volume has no links):

```bash
kubectl -n openstack exec mariadb-restore -c mariadb-backup -- sh -c 'cd /var/backup/db/openstack/mariadb &&
  ln archive-before-20270101T000000Z/mariadb.openstack.all.2026-12-31T00:00:00Z.tar.gz* archive/'
```

The original stays where it is, whatever happens to the link. Then restore one database, or all of them:

```bash
ARCHIVE=mariadb.openstack.all.2027-01-01T00:00:00Z.tar.gz
kubectl -n openstack exec mariadb-restore -c mariadb-backup -- /tmp/restore_mariadb.sh restore "$ARCHIVE" keystone
kubectl -n openstack exec mariadb-restore -c mariadb-backup -- /tmp/restore_mariadb.sh restore "$ARCHIVE" ALL
```

When the data is right, remove the pod and **start the schedule again**. Until then there are no backups.

```bash
kubectl -n openstack delete pod mariadb-restore
kubectl -n openstack patch cronjob mariadb-backup -p '{"spec":{"suspend":false}}'
```

- **A restore replaces.** Each database it restores is dropped and made again, so everything written since the backup is lost.
  Requests that use it meanwhile fail.
- **`ALL` also restores the users with their passwords of that time.** The `openstack-credential-*` Secrets must be the ones from
  then. After a rotation, or in another install, the services and the chart can't log in.
- **Look at the data after restoring one database.** The script then ignores errors, because the archive also holds databases it
  may not write, and reports success.

**After the loss of the database volume**, the server needs an empty volume, and its state ConfigMap has to go as well: as long as
that says the cluster is live, the server looks for its old data and doesn't start. With one server, and only when the volume is
really lost, because this deletes it. Pause the schedule first, as above:

```bash
kubectl -n openstack scale statefulset mariadb-server --replicas=0
kubectl -n openstack wait --for=delete pod/mariadb-server-0 --timeout=10m
kubectl -n openstack delete pvc mysql-data-mariadb-server-0
kubectl -n openstack delete $(kubectl -n openstack get configmap -o name | grep 'mariadb-state$')
kubectl -n openstack scale statefulset mariadb-server --replicas=1
```

When `mariadb-server-0` is ready, restore `ALL`.

**The update to 0.3.86 restarts MariaDB once.** An existing database takes the new settings as it is.

## ironic's cleaning network needs a DNS server

The Job that creates ironic's cleaning network gives the subnet a DNS server, which the bare-metal nodes use while they are
cleaned and deployed. It must be reachable from that network, so `network.pxe.neutron_subnet_dns_nameserver` has no default
and ironic refuses to render without it. The earlier default was one cluster's internal DNS address.

```yaml
spec:
  componentValues:
    ironic:
      network:
        pxe:
          neutron_subnet_dns_nameserver: <your DNS server>
```

To create the network yourself, switch the Job off with `manifests.job_manage_cleaning_network: false`; then the value is
not needed. **Upgrading an install that already runs ironic:** set it before you upgrade. The Job creates the subnet only
when it does not exist, so on an existing install the value changes nothing in neutron.

## Ironic: the API address a server calls

While a bare-metal server is cleaned, deployed or inspected, it runs a small agent that calls the Ironic API. Ironic tells it
where. Without a setting that is the address from the catalog, `http://ironic-api.<namespace>.svc.cluster.local:6385`, which only pods
can resolve: the server boots the agent and then waits until the timeout. So for real servers, give an address they reach from the
provisioning network, for example a node port on a node that is attached to it:

```yaml
spec:
  componentValues:
    ironic:
      network:
        api:
          node_port:
            enabled: true
      conf:
        ironic:
          service_catalog:
            endpoint_override: http://172.24.6.10:30511   # a node's address on the provisioning network
```

Without it the conductor starts and writes a warning to its log. An address that resolves only inside the cluster is refused. The
emulated driver `fake-hardware` alone needs nothing.

**What the Ironic API answers without a login.** The agent has no credentials, so Ironic leaves these paths open by design: `/`, `/v1`,
`/v1/lookup`, `/v1/heartbeat/<node>` and `/v1/continue_inspection`. A lookup answers only for a node that is being deployed, cleaned
or inspected (`restrict_lookup`, on by default), and a heartbeat needs the token from that lookup. Everything else asks for a Keystone
token. With `publicEndpoints.enabled` the host `ironic.<baseDomain>` serves the whole API, these paths included, to whoever reaches the
gateway. Ironic has addresses that work without signing in, because servers use them while they start, so with `ironic`
selected `publicEndpoints` is refused until the platform confirms with `publicEndpoints.ironicWithoutSignIn: true` (only the
platform may set it). To keep them inside, block them for that host in front of the gateway, and give the servers an `endpoint_override` that
does not go through it, such as the node port above.

## Octavia: what a load balancer needs

After the install the Octavia API answers, and load balancers can be created, listed and deleted in the database. For one that carries
traffic, Octavia starts a virtual machine (an amphora) per load balancer, and that needs things this blueprint does not make
([#163](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/163)). The worker's log names the ones that are missing.

| needed | where it goes | notes |
|---|---|---|
| A management network and two Neutron ports per node | ports named `octavia-worker-port-<hostname>` and `octavia-health-manager-port-<hostname>` | the pods stay in `Init` without them |
| The network's id | `controller_worker.amp_boot_network_list` | the amphorae get their first interface there |
| The controllers' addresses | `health_manager.controller_ip_port_list` | the addresses of the health manager ports, each with `:5555`; without them no amphora reports and failover does not work |
| A security group | `controller_worker.amp_secgroup_list` | lets the management network in on TCP 9443, and TCP 22 if you use the key pair |
| A flavor | `controller_worker.amp_flavor_id` | 1 vCPU, 1 GB memory and the disk size of the image are the usual minimum |
| An amphora image in Glance with the tag `amphora`, and its owner's project id | `controller_worker.amp_image_tag`, `amp_image_owner_id` | built with `diskimage-create.sh` from Octavia's source, for the same OpenStack release |
| A key pair, or none | `controller_worker.amp_ssh_key_name` | the default names `octavia_ssh_key`, which must exist for the admin user; set it to `""` to go without |
| Certificates | see below | the controllers and the amphorae identify each other with them |

Octavia makes all of this as the admin user in the admin project, so the network, flavor, security group and key pair must be usable there.

**Certificates.** Two certificate authorities: one signs the certificate of each amphora (its key is used by Octavia itself), the other
signs the controllers' client certificate. Octavia's guide
[describes how to make them](https://docs.openstack.org/octavia/latest/admin/guides/certificates.html). Put the files in a Secret and mount it in
`octavia_worker`, `octavia_housekeeping` and `octavia_health_manager`, all three the same:

| file | option |
|---|---|
| `/etc/octavia/certs/server_ca.cert.pem` | `certificates.ca_certificate` |
| `/etc/octavia/certs/private/server_ca.key.pem` | `certificates.ca_private_key`, with its passphrase in `certificates.ca_private_key_passphrase` |
| `/etc/octavia/certs/server_ca-chain.cert.pem` | `haproxy_amphora.server_ca` |
| `/etc/octavia/certs/private/client.cert-and-key.pem` | `haproxy_amphora.client_cert` |
| `/etc/octavia/certs/client_ca.cert.pem` | `controller_worker.client_ca` |

`pod.mounts` can be set by the platform's administrator only, in the order of the installation.

```yaml
spec:
  componentValues:
    octavia:
      conf:
        octavia:
          controller_worker:
            amp_boot_network_list: <id of the management network>
            amp_secgroup_list: <id of the security group>
            amp_flavor_id: <id of the flavor>
            amp_image_owner_id: <id of the project that owns the image>
            amp_ssh_key_name: ""
          health_manager:
            controller_ip_port_list: 172.31.0.11:5555,172.31.0.12:5555
      pod:
        mounts:                    # only the platform may set pod.mounts
          octavia_worker:          # the same under octavia_housekeeping and octavia_health_manager
            octavia_worker:
              volumeMounts:
                - name: octavia-certs
                  mountPath: /etc/octavia/certs
                  readOnly: true
              volumes:
                - name: octavia-certs
                  secret:
                    secretName: <your Secret>
                    items:
                      - key: server_ca.cert.pem
                        path: server_ca.cert.pem
                      - key: server_ca.key.pem
                        path: private/server_ca.key.pem
                      - key: server_ca-chain.cert.pem
                        path: server_ca-chain.cert.pem
                      - key: client.cert-and-key.pem
                        path: private/client.cert-and-key.pem
                      - key: client_ca.cert.pem
                        path: client_ca.cert.pem
```

This list comes from Octavia's source and guide. A load balancer that carries traffic has not been tested with this blueprint.

**The job board is off.** `conf.octavia.task_flow.jobboard_enabled` needs a Valkey or Redis server, which this blueprint does not install.
Without it each worker runs its own work, as Octavia does by default; what is lost is that a request cut off by a worker restart is
not resumed, and its load balancer stays in `PENDING_*` or ends in `ERROR`. Switched on, it needs the server's address in `jobboard_backend_hosts`.

## Trove: what a database needs

After the install the Trove API answers. To create a database, Trove also needs a guest image in Glance, a datastore version that
names it (`trove-manage datastore_version_update`), and a network from which the instances reach the message server. This blueprint makes
none of them.

## Blazar: not part of this release

Blazar records leases of compute hosts, but with the Nova image this blueprint runs (`quay.io/airshipit/nova`)
**a reservation is not enforced**: nova-scheduler needs `BlazarFilter` from the separate package `blazar-nova`, which the
image does not contain, so another project's server can be placed on a reserved host. **And at the end of a host lease
Blazar deletes every server on the reserved host, whoever owns it.** So this release does not offer Blazar: no profile
selects it, an order that lists it in `enabled` is refused with that reason, and its chart is not published. It returns
once an enforced reservation has passed a test.

Its chart stays in this repository, with the bootstrap Job that creates the aggregate `freepool`: Blazar adds hosts to it
and never creates it (a host added without it answers 404, and 409 from then on, until the Placement provider
`blazar_<host>` is deleted). To enforce reservations, the scheduler needs `blazar-nova` 10 in its image, and
`BlazarFilter`, `AggregateInstanceExtraSpecsFilter` and `AggregateMultiTenancyIsolation` among its filters.
`AvailabilityZoneFilter`, which Blazar's install guide lists, is gone from Nova 2026.2.

## Cluster size

From 0.3.75, every container requests CPU and memory (#283), and every API runs two replicas (#286).
Until then, every pod was BestEffort and requested nothing, so no size could be read from the charts.

**What the defaults request**, summed from the rendered charts (control plane = Deployments and StatefulSets, replicas
included; DaemonSets count once per node they run on):

| profile | control-plane pods | control-plane requests | DaemonSets, per node |
|---|---|---|---|
| `identity` (5 components) | 8 | 0.9 CPU, 2.2 GiB | none |
| `full-strict` (30) | 87 | 9.3 CPU, 14.0 GiB | 1.3 CPU, 1.9 GiB |
| `full` (35) | 106 | 11.4 CPU, 17.2 GiB | 1.8 CPU, 2.9 GiB |

The pods and requests in this table were summed from 0.3.x charts, when Magnum was still selected, and have not been
summed again.

So `full-strict` on three nodes requests about 13 CPU and 20 GiB, before the cluster's own system pods. During a
rollout each rolling Deployment adds one surge pod, and each hook Job requests 0.1 CPU and 128 MiB while it runs.

**The minimum cluster:**
- `identity`: one node with 2 CPU and 4 GiB allocatable. One node gives no availability: both replicas of each API
  share it.
- `full-strict`: 16 CPU and 24 GiB allocatable in all, over at least 2 nodes, so that an API survives the loss of
  one. That covers the requests, not the use: on 2026-12-25 the whole cluster, with Kubernetes, Krateo and Ceph, used about
  3 to 5 CPU and 32 GiB at rest, and 5 to 7 CPU and 39 GiB with one server and after the checks. An earlier measurement saw
  about 10 CPU during an install or upgrade. So plan 16 vCPU and 64 GB in all; the tests of 0.3.85 ran on one such
  machine with five kind nodes.

**The figures are OpenStack-Helm's own per-container ones** (mostly 100m CPU and 128 MiB requested, with a 1 GiB memory
limit). They are not measured yet; per-container measurement is #283's open half. Larger limits, each with its reason in
the chart's values.yaml, apply to the containers that need more memory:
- mariadb, rabbitmq, memcached and redis;
- APIs that fork several workers (horizon, neutron-server and neutron-rpc-server, mistral, trove, tacker, skyline,
  octavia);
- glance-api, cinder-volume, nova-compute and ovs-vswitchd.

**No CPU limits** by default. A CPU limit throttles an API worker even on an idle node, which shows up as latency and
probe timeouts rather than as a clear failure.

**Change any of it** through `componentValues.<component>`, with OpenStack-Helm's own keys:

```yaml
componentValues:
  keystone:
    pod:
      replicas:
        api: 3
      resources:
        api:
          requests:
            cpu: 500m
            memory: 512Mi
          limits:
            memory: 2Gi
```

`pod.resources.enabled: false` turns sizing off for a component. Fewer replicas also work: `pod.replicas.api: 1` brings
back a drop during each rollout, and the PodDisruptionBudget then allows the one pod to be evicted rather than block a
node drain.

**How each API stays up:**
- **Two replicas.** Every Deployment that a Service selects runs at least two replicas and rolls with
  `max_unavailable: 0` and `max_surge: 1`: a new pod is Ready before an old one goes.
- **PodDisruptionBudgets.** Each multi-replica workload has a PodDisruptionBudget with `min_available: 1`.
- **Spread.** Each prefers a different node, and a different zone when the nodes carry `topology.kubernetes.io/zone`.

The exceptions are named, never silent:
- **glance-api and tacker run one pod each.** They mount ReadWriteOnce claims, so a second pod, or a surge pod, on
  another node would wait on Multi-Attach forever. glance keeps a rolling update with `max_unavailable: 1`, and tacker
  uses Recreate. A shared store lifts this (#308).
- **redis runs one pod.** It is an unreplicated in-memory store, and a second replica would be a second, empty store
  (`hack/single-replica-serving.yaml`, #309).
- **The two metrics exporters run one pod each** (`openstack-exporter`, `openstack-mysqld-exporter`, with `monitoring` on).
  They are scrape targets, not APIs: a second replica would poll every source twice and publish every series twice. A
  rollout costs a short scrape gap (same file, #312).

`hack/validate-api-availability.py` and `hack/validate-pod-resources.py` assert all of this against the rendered
charts.

## One install per cluster

**A second OpenStack blueprint cannot be installed onto a cluster that already has one**, in any
namespace. Up to 0.3.47 the install failed in about fifteen seconds on our own capability roles:

```
Error: INSTALLATION FAILED: Unable to continue with install:
  ClusterRole "openstack-view" in namespace "" exists and cannot be imported into the
  current release: invalid ownership metadata; annotation validation error:
  key "meta.helm.sh/release-namespace" must equal "openstack2": current value is "openstack"
```

From 0.3.48 those four roles come from the per-cluster chart (next section), so they no longer
collide. The conflict moves to upstream nova's objects, when a second install reaches nova.

The charts themselves are namespace-agnostic — released into `testns`, every
`kubernetes-entrypoint` wait resolves to `testns:keystone-api`, `testns:mariadb` and so on, and no
chart reaches back into a hardcoded `openstack`. That is not what blocks a second install.
**Cluster-scoped objects are.** They are singletons on the cluster, Helm records the installing
namespace in their ownership annotations, and a second release can neither adopt nor overwrite
them:

| object | from |
| ------ | ---- |
| `ClusterRole/nova-bootstrap`, `nova-cell-setup` and both `ClusterRoleBinding`s | upstream openstack-helm's nova chart |

Up to 0.3.47 the umbrella's four capability ClusterRoles were in this table too. **Nova's are
upstream's**, and this repo tracks upstream except where upstream is demonstrably broken — an
unnamespaced bootstrap role is an upstream design choice, not a defect. So moving our four out
changed where the failure happens without making a second install work. That is why this is
documented rather than fixed.

The failure message is accurate and names the conflicting object, which is the useful half. What
it does not say is that the limit is structural, so: **one OpenStack blueprint per cluster.** A
second environment needs a second cluster.

## Capability roles and guards

From 0.3.48 these objects come from the per-cluster chart `openstack-capabilities`:
- the four capability ClusterRoles (`openstack-view`, `-provision`, `-decommission`,
  `-compute-tier-guard`);
- the compute-tier `ValidatingAdmissionPolicy` and its binding;
- the portal-visibility grant: the Role and RoleBinding `krateo-openstack-blueprints-viewer` in `openstack-system`, which let the
  groups `admins` and `devs` (`portalVisibility.groups`) list CompositionDefinitions so the portal's Blueprints page shows
  the blueprints. Until this version you applied it by hand from the `portal-visibility-rbac.yaml` release asset. That asset
  is still published, generated from this chart's template with its defaults (one source), for readers who do not install
  the chart. Both objects carry `helm.sh/resource-policy: keep`. Objects rendered through a Composition also carry
  core-provider's own labels (`krateo.io/composition-*`, `app.kubernetes.io/managed-by`) beside the two the chart sets.

An administrator installs the chart once per cluster, before any `Openstack` instance (the
`helm upgrade --install` in the install steps above).

Up to 0.3.47 the umbrella rendered them, and the umbrella is what an `Openstack` Composition
installs, so they came into existence only with the first instance:
- `openstack-provision` grants `create openstacks`, and did not exist until an `openstacks`
  object did, so it could never authorize a non-admin to create the instance;
- the compute-tier guard matches CREATE, and was installed by that create's own release, so it
  never saw the one create that mattered.

**The capability set lives in exactly one place: this chart's `values.yaml`
(`blueprints/openstack/capabilities/values.yaml`, `blueprintContract.capabilities`).** Nothing
else defines it, and nothing can override it:
- The Openstack descriptor (`<name>-blueprint-descriptor`) publishes a generated copy of that set
  (`blueprints/openstack/chart/files/capabilities.yaml`), so it advertises exactly the capabilities
  the cluster enforces. The umbrella's `values.yaml` holds the same generated copy, for the contract's validator.
- An Openstack Composition that sets `blueprintContract.capabilities` to anything else is refused at render time,
  with a message pointing at this chart. There is no `-f` to pass: a `-f` file that sets the set
  on this chart is refused by its schema too.
- To change the set, edit `blueprints/openstack/capabilities/values.yaml`, then run
  `python3 hack/gen-capabilities-chart.py` to regenerate the umbrella's copy, the chart's schema and
  the shared template. `hack/validate-capability-roles.py` fails on any generated file that differs,
  and on any render that overrides the set.

The chart still accepts a file carrying the Composition's whole spec: its other keys are ignored.

Every one of these objects carries `helm.sh/resource-policy: keep`. Uninstalling the chart, or
the umbrella, leaves them in place, because a guard should not disappear as a side effect. To
remove them, delete them explicitly:

```sh
kubectl delete clusterrole openstack-view openstack-provision openstack-decommission openstack-compute-tier-guard
kubectl delete validatingadmissionpolicybinding,validatingadmissionpolicy openstack-compute-tier-guard
```

### Upgrading from 0.3.47 or earlier: the objects change owner, and are never absent

On an existing install the umbrella's release owns these objects. Upgrade in this order:

```sh
BP_VERSION=0.3.48   # or later
# 1. The per-cluster chart takes ownership in place. Without --take-ownership helm refuses with
#    an "invalid ownership metadata" error and changes nothing.
helm upgrade --install openstack-capabilities \
  oci://ghcr.io/krateo-blueprints/charts/openstack-capabilities --version ${BP_VERSION} \
  --namespace openstack-system --take-ownership
kubectl get clusterrole openstack-view \
  -o jsonpath='{.metadata.annotations.meta\.helm\.sh/release-name}{"\n"}'
#    -> openstack-capabilities
# 2. Then upgrade the blueprint as usual.
kubectl apply -f https://github.com/krateo-blueprints/krateo-openstack-blueprint/releases/download/${BP_VERSION}/compositiondefinition-openstack.yaml
```

Why neither step can remove them:
- **Step 1** updates the live objects in place. They now name `openstack-capabilities` as their
  owner and carry `keep`.
- **Step 2:** from 0.3.48 the umbrella re-renders a capability object only while its own release
  still owns the live copy. After step 1 it owns none, so it stops rendering them. Helm's upgrade
  deletes what a release stopped rendering, but it reads `keep` from the live object first and
  skips the delete.

Done the other way round, nothing is removed either. The 0.3.48 umbrella still owns the objects,
so it re-renders them unchanged apart from adding `keep`, and step 1 then takes them over.

The ownership decision is in `templates/_capabilities.tpl`. `hack/validate-capability-roles.py`
checks it against owned, foreign, absent and partly taken-over objects, and checks that the
umbrella renders none of them on its own.

### The compute tier needs an approval

The approval for the compute tier applies to the profiles `full` and `full-strict`, and to component lists that include
Nova, directly or through another component (`octavia`, `manila`, `trove`, `cyborg`, `masakari` and `watcher` bring it).
Such an `Openstack` object carries the annotation `openstack.krateo.io/compute-approved`:

```yaml
metadata:
  annotations:
    openstack.krateo.io/compute-approved: "yes"
```

Only a user with the capability `approve-compute-tier` may set or change it: `update` on `computetiers` in the API group
`approvals.openstack.krateo.io`, the ClusterRole `openstack-approve-compute-tier`. A cluster administrator holds it
already, and it is aggregated into `org-admin`. To grant it to somebody else, next to the role that lets them provision:

```sh
kubectl -n openstack create rolebinding compute-approver --clusterrole=openstack-approve-compute-tier --user=<who>
```

A list in `spec.enabled` wins over the profile; `profile: full` asks for the annotation whatever the list holds. With
`profile: full-strict` or a list, an update that leaves `profile` and `enabled` as they are does not ask for it.

## Settings the platform can limit

`openstack-capabilities` has a new option, off by default. When it is on, users without the additional right can set or
change only the released fields of an `Openstack` object. Turn it on once per cluster:

```yaml
# values-limits.yaml
orderLimits:
  enabled: true
  # Dotted paths under spec. These are the chart's default; a list given here replaces it.
  allowedFields:
    - profile
    - enabled
    - blueprintContract.ticketing.category
    - blueprintContract.ticketing.subcategory
    - blueprintContract.ticketing.routing.defaultPriority
```

```sh
helm upgrade --install openstack-capabilities \
  oci://ghcr.io/krateo-blueprints/charts/openstack-capabilities --version ${BP_VERSION} \
  --namespace openstack-system -f values-limits.yaml
```

With it on, for a user who does not hold the right below:
- a new object may set the released fields. Every other field of `spec` is left out, carries the value the API server
  fills in when it is left out, or is empty as described below;
- an update may change the released fields. Every other field stays as it is, including one that somebody with the right
  set;
- an update that leaves `spec` alone always passes: labels, annotations, finalizers, and the move of an object to another
  blueprint version. Status is not looked at.

**An empty value counts as not set.** `{}` does, for any field the schema declares. `""` and `[]` do where the field's
default is empty or it has none, so `ociRepo: ""` is a change and `console.url: ""` is not. Emptying a value that is set
is a change, and `null` is not an empty value. Under `componentValues` only `componentValues: {}` itself counts.

A path releases the field and everything below it, so `componentValues.nova` releases all of nova's settings. A path does
not reach into a list or below a single value. A field that a later release adds is not released until you list it.
The approval for the compute tier (above) applies whether or not the option is on.

**Granting the right.** The option renders the ClusterRole `openstack-order-settings`: `update` on `ordersettings` in the
API group `approvals.openstack.krateo.io`. No API serves that resource; it exists to be granted. It is aggregated into no
predefined role. A cluster administrator holds it already; bind it for anybody else, in a namespace or everywhere, next
to the role that lets them provision:

```sh
kubectl -n team-a create rolebinding order-settings --clusterrole=openstack-order-settings --group=platform-operators
```

**What is not covered.**
- The per-component objects (`keystones`, `novas` and the others) and the `compositiondefinitions`: controllers write
  them. Who else may write them is decided by your RBAC.
- Labels and annotations of the `Openstack` object.
- Deleting an object.

Install `openstack-capabilities` at the version of the blueprint: the values the API server fills in come from the
blueprint's schema, and an older chart does not know a default that a newer release added.

Turning the option off (`orderLimits.enabled: false`, and upgrade) removes the policy, its binding and the role; they do
not carry `helm.sh/resource-policy: keep`. So does uninstalling the chart.

## Fields that only the platform may set

Some fields of an order belong to the platform, for example images and the chart repository. Only the umbrella's own
controller and holders of the new ClusterRole `openstack-privileged-fields` can set or change them. Roles that allow
every action on every resource, such as `cluster-admin`, hold the right as well. This is on by default in
`openstack-capabilities` and applies only where `openstack-capabilities` is installed.

Text fields are checked and quoted. A one-line value with a line break is refused.

An order that is accepted today can be refused after the update if it sets or changes one of these fields without the
right.

**Before updating:** install `openstack-capabilities` first. If a chart or a person sets one of the listed fields today,
bind `openstack-privileged-fields` for them. Images from other registries need the setting
`krateo-system/openstack-platform-limits`. An existing order that holds null, an empty text or an empty list at one of
these fields is refused when it is rendered; remove the key. Horizon's `True`/`False` settings take `true`/`false` or
`"True"`/`"False"`, in any case, or a number, and are written as `True` or `False`; any other value is refused.
neutron's `network.interface.tunnel`, libvirt's listen fields and `storage.ceph.sourceNamespace` refuse a value that no
interface, address or namespace could have (a space, more than 15 signs for an interface, a capital for a namespace);
empty stays valid. `conf.libvirt` is one of these fields. After installing or updating
`openstack-capabilities`, wait until one order that sets a listed field is refused (a server-side dry run is enough)
before any order is created: the API server takes the policy up some seconds after it is installed. In our test on
kind the policy refused 2 seconds after the first install and at once after an update or going back; wait for the
refusal rather than a number of seconds.

```sh
kubectl -n team-a create rolebinding privileged-fields --clusterrole=openstack-privileged-fields \
  --serviceaccount=team-a:<account>
```

To see beforehand which existing orders the new release's charts refuse, run `hack/check-orders-render.sh`
(`hack/check-orders-render/README.md`). It renders the orders in a Job on their cluster and writes for each order and
component `renders`, or the refused field paths with their rules, and no value of the order. An order that renders can
still be refused by the live cluster; that page lists what the check does not cover.

**The fields.** A path covers the field and everything below it; `*` stands for any one key. "anyone" means an integer
value; "anyone may switch off" means `false`, while `true` is the platform's. The lists are `privilegedFields` in the
values of `openstack-capabilities` and its `files/generated-fields.json`.

<!-- fields table: generated by hack/gen-privileged-fields.py, do not edit -->
| Field under `spec` of a component object, or `spec.componentValues.<component>` of an `Openstack` object | Who may set it |
|---|---|
| `backup.external_ceph_rbd.admin_keyring` | platform |
| `bootstrap.image.script` | platform |
| `bootstrap.image.source_base` | platform |
| `bootstrap.image.structured` | platform |
| `bootstrap.script` | platform |
| `bootstrap.structured.flavors` | platform |
| `bootstrap.structured.images` | platform |
| `bootstrap.structured.segments` | platform |
| `bootstrap.volume_qos` | platform |
| `bootstrap.volume_types` | platform |
| `bootstrap.wait_for_computes.scripts` | platform |
| `conductor.extraContainers` | platform |
| `conductor.http.init_script` | platform |
| `conductor.http.script` | platform |
| `conductor.initContainers` | platform |
| `conductor.pxe.init_script` | platform |
| `conductor.pxe.script` | platform |
| `conf.apache` | platform |
| `conf.archive_deleted_rows.before.date` | platform |
| `conf.archive_deleted_rows.max_rows.rows` | platform |
| `conf.backends` | platform |
| `conf.backup.mysqldump_options` | platform |
| `conf.backup.validateData.ageOffset` | platform |
| `conf.ceph.admin_keyring` | platform |
| `conf.ceph.cinder.keyring` | platform |
| `conf.ceph.cinder.user` | platform |
| `conf.cinder.DEFAULT.backup_posix_path` | platform |
| `conf.cinder.coordination.backend_url` | platform |
| `conf.cinder_api_uwsgi.uwsgi.stats` | platform |
| `conf.cinder_sudoers` | platform |
| `conf.cloudkitty_sudoers` | platform |
| `conf.database.00_base` | platform |
| `conf.database.99_force` | platform |
| `conf.database.config_override` | platform |
| `conf.database.my` | platform |
| `conf.db_purge.before` | platform |
| `conf.db_purge.min_days` | platform |
| `conf.dnsmasq` | platform |
| `conf.dynamic_options.script` | platform |
| `conf.glance.file.filesystem_store_datadir` | platform |
| `conf.glance.glance_store.default_swift_reference` | platform |
| `conf.glance_api_uwsgi.uwsgi.stats` | platform |
| `conf.glance_sudoers` | platform |
| `conf.gnocchi.storage.ceph_username` | platform |
| `conf.gnocchi.storage.provided_keyring` | platform |
| `conf.gunicorn` | platform |
| `conf.hooks.scripts` | platform |
| `conf.horizon.apache` | platform |
| `conf.horizon.custom_panels` | platform |
| `conf.horizon.extra_panels` | platform |
| `conf.horizon.local_settings.config.pwd_validator_help_text` | platform |
| `conf.horizon.local_settings.template` | platform |
| `conf.horizon.local_settings_d` | platform |
| `conf.horizon.security` | platform |
| `conf.hypervisor.host_interface` | platform |
| `conf.hypervisor.host_network_cidr` | platform |
| `conf.init_modules.script` | platform |
| `conf.keystone.identity.domain_config_dir` | platform |
| `conf.keystone_api_uwsgi` | platform |
| `conf.ks_domains` | platform |
| `conf.kubernetes.cgroup_controllers` | platform |
| `conf.libvirt` | platform |
| `conf.manila.db_purge.before` | platform |
| `conf.manila_sudoers` | platform |
| `conf.mariadb_server.setup_wait.duration` | platform |
| `conf.mariadb_server.setup_wait.iteration` | platform |
| `conf.masakari_sudoers` | platform |
| `conf.monitors.hostname_domain` | platform |
| `conf.mpm_event` | platform |
| `conf.neutron_sudoers` | platform |
| `conf.nginx` | platform |
| `conf.nova.DEFAULT.state_path` | platform |
| `conf.nova.serial_console.proxyclient_address` | platform |
| `conf.nova.spice.server_listen` | platform |
| `conf.nova.spice.server_proxyclient_address` | platform |
| `conf.nova.vnc.server_listen` | platform |
| `conf.nova.vnc.server_proxyclient_address` | platform |
| `conf.nova_sudoers` | platform |
| `conf.octavia.health_manager.bind_port` | platform |
| `conf.openvswitch_db_server.ptcp_port` | platform |
| `conf.ovs_dpdk.bonds` | platform |
| `conf.ovs_dpdk.cgroup_cpuset_cpus` | platform |
| `conf.ovs_dpdk.cgroup_cpuset_mems` | platform |
| `conf.ovs_dpdk.driver` | platform |
| `conf.ovs_dpdk.hugepages_mountpath` | platform |
| `conf.ovs_dpdk.lcore_mask` | platform |
| `conf.ovs_dpdk.mem_channels` | platform |
| `conf.ovs_dpdk.nics` | platform |
| `conf.ovs_dpdk.pmd_cpu_mask` | platform |
| `conf.ovs_dpdk.socket_memory` | platform |
| `conf.ovs_dpdk.vhost_iommu_support` | platform |
| `conf.ovs_dpdk.vhostuser_socket_dir` | platform |
| `conf.ovs_hw_offload.enabled` | platform |
| `conf.ovs_other_config.handler_threads` | platform |
| `conf.ovs_other_config.revalidator_threads` | platform |
| `conf.ovs_user_name` | platform |
| `conf.pdns.webserver-port` | platform |
| `conf.placement.DEFAULT.log_dir` | platform |
| `conf.plugins.ml2_conf.ovn.ovn_nb_connection` | platform |
| `conf.plugins.ml2_conf.ovn.ovn_sb_connection` | platform |
| `conf.plugins.openvswitch_agent.agent.tunnel_types` | platform |
| `conf.pools` | platform |
| `conf.poststart` | platform |
| `conf.processor_metrics` | platform |
| `conf.rally_tests.clean_up` | platform |
| `conf.rally_tests.templates.*.template` | platform |
| `conf.rootwrap` | platform |
| `conf.rootwrap_filters.*.content` | platform |
| `conf.security` | platform |
| `conf.software.apache2` | platform |
| `conf.sso_callback_template` | platform |
| `conf.swift_store` | platform |
| `conf.tests.params` | platform |
| `conf.tftp_map_file` | platform |
| `conf.vencrypt.cert_init_sh` | platform |
| `conf.wsgi_cfn` | platform |
| `conf.wsgi_cinder` | platform |
| `conf.wsgi_heat` | platform |
| `conf.wsgi_keystone` | platform |
| `conf.wsgi_nova_api` | platform |
| `conf.wsgi_nova_metadata` | platform |
| `conf.wsgi_placement` | platform |
| `conf.wsgi_script` | platform |
| `console.console_kind` | platform |
| `console.novnc.compute.vncserver_proxyclient_interface` | platform |
| `console.novnc.compute.vncserver_proxyclient_network_cidr` | platform |
| `console.novnc.vncproxy.vncserver_proxyclient_interface` | platform |
| `console.novnc.vncproxy.vncserver_proxyclient_network_cidr` | platform |
| `console.serial.compute.server_proxyclient_interface` | platform |
| `console.serial.compute.server_proxyclient_network_cidr` | platform |
| `console.serial.proxy.server_proxyclient_interface` | platform |
| `console.serial.proxy.server_proxyclient_network_cidr` | platform |
| `console.spice.compute.server_proxyclient_interface` | platform |
| `console.spice.compute.server_proxyclient_network_cidr` | platform |
| `console.spice.proxy.server_proxyclient_interface` | platform |
| `console.spice.proxy.server_proxyclient_network_cidr` | platform |
| `dependencies.*.*.custom_resources` | platform |
| `dependencies.*.custom_resources` | platform |
| `endpoints.*.host_fqdn_override` | platform |
| `endpoints.*.hosts` | platform |
| `endpoints.*.namespace` | platform |
| `endpoints.ceph_object_store.auth.glance.password` | platform |
| `endpoints.ceph_object_store.auth.glance.username` | platform |
| `endpoints.compute_metadata.ip.ingress` | platform |
| `endpoints.identity.auth.glance.password` | platform |
| `endpoints.identity.auth.glance.project_domain_name` | platform |
| `endpoints.identity.auth.glance.project_name` | platform |
| `endpoints.identity.auth.glance.user_domain_name` | platform |
| `endpoints.identity.auth.glance.username` | platform |
| `extraObjects` | platform |
| `health_probe.logging.level` | platform |
| `hosts_uuids` | platform |
| `identity.openrc` | platform |
| `images.*` | platform |
| `jobs.*.extra_command` | platform |
| `jobs.cell_setup.extended_wait.duration` | platform |
| `jobs.cell_setup.extended_wait.iteration` | platform |
| `jobs.ovn_db_sync.sync_mode` | platform |
| `jobs.purge_deleted.purge_age` | platform |
| `jobs.service_cleaner.sleep_time` | platform |
| `libvirt.extraContainers` | platform |
| `manifests` | anyone may switch off |
| `memcached.extraContainers` | platform |
| `memcached.extraServicePorts` | platform |
| `mysqld_exporter.port` | platform |
| `network.*.ingress.annotations` | platform |
| `network.*.service.annotations` | platform |
| `network.health_manager.interface_mtu` | platform |
| `network.interface.sriov` | platform |
| `network.interface.tunnel_network_cidr` | platform |
| `network.port` | platform |
| `network.ssh.from_subnet` | platform |
| `network.ssh.public_key` | platform |
| `network.worker.interface_mtu` | platform |
| `network_policy.*.egress` | platform |
| `network_policy.*.ingress` | platform |
| `openstack_exporter.cloud` | platform |
| `openstack_exporter.endpoint_type` | platform |
| `openstack_exporter.port` | platform |
| `openvswitch.extraContainers` | platform |
| `pod.extraContainers` | platform |
| `pod.extraVolumes` | platform |
| `pod.mounts` | platform |
| `pod.priorityClassName` | platform |
| `pod.probes.*.*.*.params` | platform |
| `pod.probes.*.*.*.params.initialDelaySeconds` | anyone |
| `pod.probes.*.*.*.params.periodSeconds` | anyone |
| `pod.probes.*.*.*.params.timeoutSeconds` | anyone |
| `pod.probes.*.*.*.params.successThreshold` | anyone |
| `pod.probes.*.*.*.params.failureThreshold` | anyone |
| `pod.probes.*.*.*.params.terminationGracePeriodSeconds` | anyone |
| `pod.probes.redis.redis.liveness.reply_timeout` | platform |
| `pod.probes.redis.redis.readiness.reply_timeout` | platform |
| `pod.probes.server.mariadb.readiness.disk_usage_percent` | platform |
| `pod.runtimeClassName` | platform |
| `pod.security_context` | platform |
| `pod.useHostNetwork` | platform |
| `pod.user.nova.uid` | platform |
| `ring.devices` | platform |
| `ring.min_part_hours` | platform |
| `ring.partition_power` | platform |
| `ring.replicas` | platform |
| `ring.shared_storage.mount_path` | platform |
| `volume.use_local_path` | platform |
| `volume.use_local_path_for_single_pod_cluster` | platform |
<!-- end of the fields table -->

| Field under `spec` of an `Openstack` object | Who may set it |
|---|---|
| `ociRepo` | platform |
| `installDefinitions` | platform |
| `publicEndpoints.proxyNamespace` | platform |
| `publicEndpoints.networkPolicy.allowNamespaces` | platform |
| `publicEndpoints.tls.issuerRef` | platform |
| `publicEndpoints.gatewayClassName` | platform |
| `publicEndpoints.ironicWithoutSignIn` | platform |
| `monitoring.otlpEndpoint` | platform |
| `external.uplinks` | platform |
| `console` | platform: `console.horizonUrl`, its removal too; anyone: `url`, `label`, `projectId`, `requiresAcr` |
| `blueprintContract` | platform, its removal too; anyone: `ticketing.category`, `ticketing.subcategory`, `ticketing.routing.defaultPriority` |
| `accessEndLimitSeconds` | platform, its removal too |

**When an order is placed.** `openstack-capabilities` refuses an `Openstack` object, or a component object (`Keystone`,
`Nova` and the others), that sets or changes a field of the platform, unless the sender may `update`
`privilegedfields` in the API group `approvals.openstack.krateo.io` for that object. The ClusterRole
`openstack-privileged-fields` grants it; it is aggregated into no predefined role, so `operator`, `tenant-admin` and
`org-admin` do not hold it, and neither does a role with every verb on `composition.krateo.io`. Roles that allow every
action on every resource, such as `cluster-admin`, hold the right as well. An update that leaves a
field as it is passes, and so does removing one, outside `blueprintContract`, `console` and `accessEndLimitSeconds`: the chart's default
then applies. What the platform set in those three, only the platform may remove: without `accessEndLimitSeconds`, for example, there is
no limit. Whoever may delete an
order can still order again without the platform's `accessEndLimitSeconds`, so a platform that needs the limit must set
it at ordering time. `{}` passes, and so does the default
the schema of an `Openstack` object fills in; `null`, `""` and `[]` count as set, at the field and above it. Where a
field's path needs a map, a value of another shape (`null`, a list, a string) is refused unless it is unchanged. `console`
is the exception: `console: null` is an empty console, so it passes unless the order holds a `console.horizonUrl`. An
order that already holds such a value passes an update that leaves it as it is; the umbrella refuses it at render.

**The integration declaration.** `blueprintContract` is the platform's as a whole: identity, role mapping, the addresses
in `sso`, usage, health, tagging, the help desk queue and every field a later version adds. Three fields of it
stay open, the same ones `orderLimits` releases: `ticketing.category`, `ticketing.subcategory` and
`ticketing.routing.defaultPriority`. Everything else in it is refused when it is set, changed or removed, also by
replacing a section or the whole of it; `{}` in place of a section an order does not hold passes. An order that carries values the platform set can still be changed everywhere
else, and in the three open fields. The list is `privilegedFields.openstackClosedFields`: a part of an `Openstack`
object, and the paths below it that stay open. An order may send the open fields without the other sections; the chart's
values fill those in. `ticketing.subcategory` and `ticketing.routing.defaultPriority` need `ticketing.category` beside them.

**Horizon's address.** `console.horizonUrl` is the platform's too, by the same list; the other fields of `console` stay
open. An account that sets it in an order needs the right above.

**Which published addresses nobody else can move.** Only the ones the platform writes into the contract itself:
`blueprintContract.sso.deepLink.urlTemplate` and `blueprintContract.sso.logout.backchannelLogoutUrl` (`sloUrl` with mode
`saml-slo`). With both set, the descriptor carries them as given, whatever else the order holds. Where the contract keeps the chart's
placeholders, the descriptor takes its addresses from the order, and these fields of it are open to whoever may order:

| Open field | What it decides in the descriptor |
| --- | --- |
| `console.url` | the sign-in address (`sso.deepLink.urlTemplate`), also beside a `console.horizonUrl` of the platform |
| `publicEndpoints.enabled`, `publicEndpoints.baseDomain` | the sign-in address without `console.url`, and the sign-out address without `console.horizonUrl` |
| `componentValues.horizon.conf.horizon.backchannel_logout.enabled` | off: no sign-out address, so no descriptor, also with `console.horizonUrl` set |
| `enabled`, `profile` | Horizon left out: no sign-out address, so no descriptor, also with `console.horizonUrl` set |

So a platform whose addresses must not move sets both in `blueprintContract.sso`, not `console.horizonUrl` alone. With `orderLimits` on,
of these only `enabled` and `profile` stay open.

**While an older version is served too.** During an update the API server can serve the earlier version of the
`Openstack` kind beside the new one. A request through a version that does not declare `console.horizonUrl` or
`accessEndLimitSeconds` loses them without the policy seeing it, so set these two once the older version is no longer served.

**The umbrella's controller.** It holds the right by a ClusterRoleBinding that names its ServiceAccount exactly, never a
namespace's group: `openstacks-v<version>` in the namespace core-provider runs in, `krateo-system` by default, where
`<version>` is the chart's version lowercased with every run of other signs as one dash (`0.3.89` gives
`openstacks-v0-3-89`, `0.3.89-main.g1a2b3c4` gives `openstacks-v0-3-89-main-g1a2b3c4`). During a version change both
the running version's controller and the next one's write component objects, so both are bound: list the other version
under `controller.versions`. In a controller pool the pool's account, `cdc-pool-<pool>`, is bound instead:

```yaml
# values-privileged-fields.yaml
privilegedFields:
  controller:
    namespace: krateo-system   # where core-provider runs
    name: ""                   # empty: openstacks-v<this chart's version>
    versions:                  # the version a change comes from (or goes to): its controller is bound as well
      - 0.3.88
    pool: ""                   # set: the pool's account cdc-pool-<pool> is bound, and no per-version one
    extraServiceAccounts: []   # any other account
```

Install `openstack-capabilities` at the version of the blueprint, with the running version under
`controller.versions`, before the blueprint itself when you upgrade; remove the old version from the list once the
change is done.

**When a chart is rendered.** Every component chart, and the umbrella for each `componentValues` entry, refuses to render
when its values hold:
- any value of `extraObjects`, `conductor.initContainers`, `conductor.extraContainers`, `libvirt.extraContainers`,
  `openvswitch.extraContainers`, `memcached.extraContainers`, `memcached.extraServicePorts`, `pod.extraContainers` or
  `pod.extraVolumes`;
- a `hostPath` volume under `pod.mounts`;
- `images.local_registry.active`, `volume.use_local_path.enabled` or
  `volume.use_local_path_for_single_pod_cluster.enabled` set to `true`;
- an image in `images.tags` from a repository that no default image of the charts comes from (the list is exact);
- a line break or another control character (C0, DEL, C1), U+2028, U+2029, U+FEFF, U+FFFE or U+FFFF, in a one-line
  value or in a key (in a field of many lines of text, and in a value of `conf.horizon.local_settings.config.raw`, tab,
  line feed and a carriage return before a line feed pass); in a field a chart's manifest writes as it is, also a YAML sign first, `-` or `?` alone,
  `:` last, `: ` or ` #`;
- a key of `conf.horizon.local_settings.config.raw` that is not a Python name, alone or with an index of plain words or
  digits (`NAME`, `NAME["key"]`, `NAME['key'][0]`);
- values that `toYaml` cannot write.

Values that a chart writes into a setting, a script or a configuration file of its own default text are written with
`toJson`, held by the chart's schema to plain words (for example libvirt's
`conf.dynamic_options.libvirt.listen_address` and `listen_interface`), written by a helper of the chart as one of its
own words (Horizon's `True`/`False` settings: `True` or `False`), or in the table above.

The umbrella sees only what an order sets, so it also refuses, when an order sets them at all (`null`, `""` and `[]`
included, and a value above them that is not a map), the other fields of the table above with "platform" (except `conf.software.apache2` and `conf.wsgi_keystone`, which the admission check alone
decides, as it decides a switch of `manifests` turned on), and `ociRepo` other than its default. In the rest of an order's spec, outside `componentValues`, the same
rule for text holds: a line break or another such character in a value or in a key is refused, outside the fields whose
default is text of many lines, and a field the umbrella's manifests write as they are must be one line of plain text.

The platform allows such a field in the ConfigMap `openstack-platform-limits` in `krateo-system`, which no values file
can name. The message of a refused render gives each field's name in brackets: list it under `fields`.

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: openstack-platform-limits
  namespace: krateo-system
data:
  # The names the message gives in brackets, one per line.
  fields: |
    extraObjects
    pod.useHostNetwork
  # More image repositories, one per line. One ending in "/" allows every repository below it.
  registries: |
    registry.example.com/openstack/
```

The ConfigMap is read only when such a field is set. Without it, nothing is allowed; a render without a cluster
(`helm template`) cannot read it, and allows nothing either. An installation whose order already holds such a field stops
at the revision it runs: the render fails and names the field, nothing is upgraded and nothing is removed.

**Who decides.** Whoever may write ConfigMaps in `krateo-system` may write `openstack-platform-limits`: grant that right
to the platform's operators only, and check who holds it (`kubectl auth can-i create configmaps -n krateo-system --as
<user>`, and `update`, `patch`). The same holds for the right to `update` `privilegedfields` and for the right to
install `openstack-capabilities`.

**Limits.** A list of repositories limits where images come from, not which image of an allowed repository is used. The
render-time check of a component chart sees its values with the chart's defaults, so it refuses only what a default
never holds; the umbrella and the check when the order is placed cover the rest.

**Tested with** kind (Kubernetes 1.36, one node), where core-provider does not serve the umbrella:
- The admission check: the API server accepts the policy (198 validations) with no type-check warnings; each field
  tried is refused without the right and accepted with it; the controller's account is matched by its exact name (an
  account of the same name in another namespace is refused); a version change binds the controllers of both versions.
  Admission plus a server dry run of a whole order takes about 60–70 ms.
- During two updates of the policy, a refusal asked throughout never passed.
- The render-time check and its ConfigMap in the component charts: refused without the ConfigMap, allowed with it,
  refused to an identity that may not read it. The umbrella's refusal; the umbrella with a field the ConfigMap allows
  is not yet measured on a cluster.
- The orders of earlier versions (`hack/fixtures/privileged-fields`: 0.4.1, 0.4.2, 0.5.5), refused without the right
  and accepted with it.
- 531 insertions in helper templates are not scanned (the gate prints the number).
- A `null` in `componentValues` is kept by the API server as sent; whether it reaches the component object is not
  measured.
- Not measured: the refusal through core-provider's own render; inside a customer's own platform (a virtual cluster per
  customer).

## Public endpoints: the APIs and Horizon over HTTPS (#311)

Off by default. Without it, OpenStack is reachable from inside the cluster only, and up to 0.3.83 also Horizon on NodePort 31000 over
plain HTTP; the public catalog URLs are the internal ones from 0.3.75 (#451), and up to 0.3.74 they point at Services nothing
serves. With `publicEndpoints.enabled`, the orchestrator renders
one Gateway API `Gateway` and an `HTTPRoute` per public endpoint of every selected component, and moves each public
catalog URL to `https://<service>.<baseDomain>`:

```yaml
spec:
  publicEndpoints:
    enabled: true
    baseDomain: cloud.example.com          # keystone.cloud.example.com, nova.cloud.example.com, ...
    tls:
      issuerRef:
        name: krateo-selfsigned-ca         # any cert-manager ClusterIssuer (or kind: Issuer)
    networkPolicy:
      nodeCIDRs:
        - 192.168.10.0/24                  # your nodes' address range (example); see "nodeCIDRs" below
      allowNamespaces:
        - krateo-system                    # e.g. where the OpenStack KOG operators run
```

**Prerequisites:** a Gateway API implementation (the CRDs plus a controller for `gatewayClassName`, default
`agentgateway`) and cert-manager. Krateo's installer brings both with `features.ingress`. On a live cluster the
orchestrator refuses to render, with the reason on its status, while the Gateway API or cert-manager CRDs are absent.
Then point DNS for the hostnames, or a wildcard `*.<baseDomain>`, at the Gateway's address
(`kubectl -n openstack get gateway openstack-gateway`). Krateo's `features.externalDns` does that from the HTTPRoutes.
Set `gateway.addresses` to a reserved IP so a rebuild keeps the records valid.

Nothing here is specific to a cloud. The class, the issuer, the domain and the node CIDRs are all inputs, and the
chart renders no load-balancer annotations and assumes no DNS provider. How the Gateway gets an external address
(a cloud load balancer, MetalLB, or something else) is up to the Gateway API implementation.

**What it renders and changes:**

- **The Gateway** `openstack-gateway`: an HTTPS listener on 443 with the Certificate `openstack-gateway-tls`, and an
  HTTP listener on 80 that only redirects to HTTPS.
- **The Certificate:** issued by `tls.issuerRef` for every routed hostname. A private CA (such as Krateo's
  `krateo-selfsigned-ca`) needs clients to trust it: `export OS_CACERT=ca.crt`, or `openstack --os-cacert ca.crt`. An
  ACME issuer must be able to validate every hostname. DNS-01 works; an HTTP-01 solver attached to a different Gateway
  cannot.
- **One HTTPRoute per public endpoint:** every catalog service a selected chart registers, plus Horizon and the noVNC
  console proxy. Each route sends to that component's ClusterIP Service. Every response carries
  `Strict-Transport-Security: max-age=31536000`. Every request gets `X-Forwarded-Proto: https`, overwriting what the
  client sent, so the services' proxy-header parsing cannot be lied to.
- **Never routed:** nova-metadata, RabbitMQ (and its management UI), MariaDB, memcached.
- **Each component's public endpoint** (`endpoints.<type>.host_fqdn_override.public`, scheme `https`, port 443) moves to
  its hostname. Its `[oslo_middleware] enable_proxy_headers_parsing` is set, so version-discovery links say `https`.
  Its own Ingress objects are switched off: they were inert, because no controller serves their class. nova's noVNC
  base URL and glance's CORS origin follow too.
- **Horizon:** its Service is `ClusterIP`, whatever you set for it. Its cookies become `Secure`, it
  trusts `X-Forwarded-Proto`, and it accepts CSRF only from `https://horizon.<baseDomain>`. It answers only requests for
  `horizon.<baseDomain>`, for its Service `horizon-int` and for `localhost` (`kubectl port-forward`).
- **Skyline has no public address.** No route is made for it: its session cookie carries neither `Secure` nor `HttpOnly`,
  and its containers run as root (both as upstream ships them). Use Horizon from outside, and Skyline through
  `kubectl port-forward`.
- **An ingress NetworkPolicy for the install namespace.** It denies everything by default, then allows:
  - this namespace;
  - `nodeCIDRs`. These are required: neutron's agents, nova-compute, libvirt and openvswitch run on the host network,
    so their traffic arrives from node addresses. List every address a node sends from. Many network plugins give each
    node a second one, from the pod range (often the first address of the node's pod range, on an interface such as
    `cni0`), and a node uses it to reach the pods it runs itself. If it is missing, the agents on the node that runs
    RabbitMQ never become Ready (`RabbitMQ sockets not Established`). Add these as single addresses (`10.244.2.1/32`),
    never the whole pod range: that would let every pod in. To see the address, run `ip route get <pod IP>` on the node
    that runs the pod and read `src`;
  - the Gateway's proxy pods, to the routed backends' ports;
  - the internet, to the proxy pods only;
  - `allowNamespaces`.

  Nothing else crosses into the namespace. That includes the OpenStack KOG operators, unless you list their
  namespace. Set `networkPolicy.enabled: false` to leave policy to yourself.

  The policies select every pod that lacks the label `krateo.io/networkpolicy-exempt`. A pod given that label is
  selected by none of them and is left unrestricted: an explicit, visible opt-out.

**Traffic inside the cluster is not encrypted by the blueprint.** HTTPS ends at the Gateway. From there, and between the
services, MariaDB, RabbitMQ and Memcached, traffic is plain. The NetworkPolicy above limits who can connect; it encrypts
nothing. If your network between the nodes is not trusted, use the encryption of your network plugin (several offer
WireGuard). Check three things in its documentation first:
- whether it covers pods on the host network and the nodes' own traffic. neutron's agents, nova-compute, libvirt and
  openvswitch run there, and so do the VXLAN packets of the servers' networks;
- that traffic between two pods on the same node usually stays plain;
- the MTU: encryption takes bytes from each packet. When it covers the VXLAN packets, set `network.underlayMTU` to what
  is left.

We have not tested an installation with such encryption.

**Turning it on for an existing install** changes the values of every component it touches once, so each runs a helm
upgrade. The ks-endpoints hooks then re-register the public catalog URLs. Anyone using Horizon's NodePort must
move to `https://horizon.<baseDomain>`.

**Up to 0.3.84 this cannot be installed** (#596). The port in each public address becomes the text `%!f(int64=443)`, so
Keystone refuses the address and the jobs `<component>-ks-endpoints` never complete. With more than 16 public services the
API server also refuses the route that redirects HTTP to HTTPS (`spec.hostnames: Too many`).

**Verified on 26 December 2026** with a pre-release of 0.3.85: `profile: full-strict`, a new installation on a kind cluster (Kubernetes
1.36, several nodes on one machine) with agentgateway, cert-manager and a private CA. Called from outside the cluster:

- A token through `https://keystone.<baseDomain>/v3`; the catalog lists only `https://...<baseDomain>` public addresses, and each routed
  service answered a call of its own through its public address.
- Every name sends `Strict-Transport-Security`, and `http://` answers 301. A browser signs in to Horizon with `Secure` cookies.
- The NetworkPolicy refuses a pod of another namespace at memcached, MariaDB, RabbitMQ and `keystone-api`, and lets a namespace in
  `allowNamespaces` through.
- A server boots, gets its address, and its noVNC console page opens.
- A name that is not routed answers 404, and so does an internal name such as `keystone-api.openstack.svc`.
- `gateway.addresses` moves the Gateway to the address given.

Not tested: a cloud's own load balancer, an ACME issuer, another Gateway implementation, and turning this on for an existing install.
`hack/validate-public-endpoints.py` checks the rendered objects and every component chart rendered with the values the orchestrator gives it.
If your cluster's network plugin does not enforce NetworkPolicy, the policies above protect nothing: try from a pod in another namespace.

Two consequences to know:

- **In-cluster clients that use the public interface now reach the external hostname, so they need cluster DNS to
  resolve it and must trust the CA.** heat's own heat client (`clients_heat`, publicURL, as upstream) and castellan's
  `barbican_endpoint_type` (upstream default `public`, used by nova and cinder for encrypted volumes) are two such
  clients. Before this they reached a Service with no pods.
- **Not routed in this release:** Skyline, and nova's spice and serial consoles.

**The console link.** The Openstack resource publishes where to open the console as `status.url` (button text `status.urlLabel`): `console.url`, else
`https://horizon.<baseDomain>` once the routes above exist. To open it in a project, set its id and the address becomes Horizon's project switch:

```yaml
spec:
  console:
    projectId: 0123456789abcdef0123456789abcdef
```

gives `https://horizon.<baseDomain>/auth/switch/0123456789abcdef0123456789abcdef/`. See `docs/configuration.md`, "`console`".

## Removing an installation

Delete what you created through the KOG providers first (servers, volumes, networks), while OpenStack still answers. Then delete
the Openstack resource, which removes every component.

Three things are kept on purpose, so that a mistaken delete can be undone by installing again:

- **the volumes of MariaDB and RabbitMQ**, `mysql-data-mariadb-server-0` and `rabbitmq-data-openstack-rabbitmq-0`, and Glance's
  `glance-images` where the images are on a volume;
- **the generated credentials**, the Secrets named `openstack-credential-*`, with `keystone-fernet-keys`,
  `keystone-credential-keys` and `powerdns-api-key`. The kept database still expects these passwords;
- **the resources of the external networks**, `NeutronNetwork` and `NeutronSubnet` named `external-<name>`. They hold the ids
  under which the kept database knows the networks, so the next order takes up the same networks with their floating
  addresses. Without an order they do nothing. Leave neutron-kog installed too: README "External networks".

Keep the volumes and the credentials, or delete both: the database accepts only the passwords it was created with. Deleting them is final: what was
encrypted with these keys, for example Barbican's secrets, cannot be read again.

Swift's objects stay too, on the nodes' own devices, and even after the namespace is deleted. They can be read again only with the
two Secrets described in "swift's hash path secrets" and the same project ids: keep a copy of the Secrets and a backup of
Keystone's database outside the cluster.

## Editing or deleting a root Secret

Each generated credential's root is an External Secrets Operator `ExternalSecret` (`refreshPolicy: CreatedOnce`,
`creationPolicy: Owner`) writing the Secret `openstack-credential-<id>`. What touching that Secret does, from ESO
v2.14.0's source (`pkg/controllers/externalsecret/externalsecret_controller.go:370`, `isSecretValid`):

- **Editing its data regenerates it.** ESO skips a refresh only while the Secret's data still matches its data-hash
  annotation. An edit breaks that, and ESO writes a **fresh random value**, neither the one you wrote nor the old one.
  The services keep the value they were given until their own copies refresh, so an edit is an uncoordinated
  rotation, not a way to set a password.
- **Deleting it** does the same: ESO recreates it with a new value.
- **The blueprint detects both and reports them.** It latches a sha256 of each generated root (ConfigMap
  `openstack-credential-generations`). A root whose data changes is listed on the Openstack resource's
  `status.credentialDrift` by its Secret's name, and a ConfigMap `openstack-credential-drift-<Secret>` shows why and the
  root's current sha256. **No live credential follows it:** every projection of a generated root refreshes only when it
  itself changes (`refreshPolicy: OnChange`), so the services and their backends keep the previous value.
- **To accept the new value** (when you know the edit was deliberate and will set it in the backend yourself), set the
  sha256 the report shows. It re-baselines only if that is still the root's current data:

```yaml
credentialDrift:
  acknowledge:
    openstack-credential-oslo-db-keystone: "<sha256 from ConfigMap openstack-credential-drift-openstack-credential-oslo-db-keystone>"
```

### Which credentials rotate

Only the RabbitMQ service users, with `messaging.backend: operator` (#309): `rotate.oslo-messaging-<service>` for each
messaging component whose rabbit-init runs (the schema rejects any other id, and the umbrella refuses `rotate` with the
chart-mode broker, where nothing would rotate). Every other credential rotates only through a release that introduces a
new root, as the "Upgrading to …" sections below describe.

- **A rotation is a new root, never a changed one.** `rotate.oslo-messaging-heat: "<token>"` makes the umbrella mint
  `openstack-credential-oslo-messaging-heat-g<first 8 hex of sha256(token)>`, once, stamped with the root it replaces.
  Use the current time as the token.
- **Keep the token set to its last value afterwards.** Removing it is refused (it would re-activate the old root), and
  so is a token whose generation already existed. Rotate again with a new token.
- **The active generation** is the root the component's Composition references:
  `kubectl -n openstack get heat heat -o jsonpath='{.spec.endpoints.oslo_messaging.auth.heat.passwordFrom.secret}'`.

### Rotating a RabbitMQ service user

One step: set `rotate.oslo-messaging-<service>` to a new token (the current time) and apply. The umbrella does the rest
over the next reconciles, deriving each step from what exists in the cluster (#309 C2):

1. **Minting.** The new root, and the umbrella's projection of it,
   `<service>-rabbitmq-topology-user-g<8 hex>` (username `<service>-g<8 hex>`). Once that Secret exists, the service's
   release renders a second RabbitMQ user, `<service>-rabbitmq-user-g<8 hex>`, with its own Permission on the same vhost,
   so no queue moves. Both users work.
2. **Switch.** Once the new User is Ready, the service's Composition names the new root and username. Every pod of the
   service rolls: each pod template carries `krateo.io/messaging-generation: -g<8 hex>`, because nothing else in a pod
   template changes when only a Secret that External Secrets projects changes. Pods restarting meanwhile wait on the
   active generation's User.
3. **Draining.** The previous user stays until every reader has moved:
   - every Deployment, StatefulSet, DaemonSet and CronJob of the release carries the new generation, and has rolled out
     as `kubectl rollout status` judges it (kubectl v1.36.4). A StatefulSet partition counts as not rolled while any pod
     is below it;
   - no Job or CronJob Job is still running;
   - the service's release for the switched spec has been applied, **hooks included**: its Composition's
     `status.observedGeneration` has caught up. core-provider's controller writes it only after the helm upgrade,
     which runs and waits for the hooks, has succeeded. A Composition marked `krateo.io/hooks-unverified` waits until
     you have checked its hooks and removed the mark;
   - the service's projections of the new root (`<service>-rabbitmq-user`, `<service>-transport`) have synced, so every
     pod started from then on reads the new credential.
4. **Retired.** The previous user leaves the release. Its User is deleted, and the topology operator deletes the
   RabbitMQ user.

While a rotation is in progress, `status.credentialRotation` lists its id. ConfigMap
`openstack-credential-rotation-<id>` shows the phase (`minting` or `draining`) and what it waits on:

```
kubectl -n openstack get configmap openstack-credential-rotation-oslo-messaging-heat -o jsonpath='{.data.blockers}'
```

**Some waits need you; nothing is forced.**
- A StatefulSet or DaemonSet with `updateStrategy: OnDelete`, or a bare Pod, never moves by itself. Delete its pods, one
  at a time.
- A partition above 0 keeps its pods on the previous user. Set the partition to 0.
- A workload the umbrella cannot read is kept as a blocker, never assumed rolled.
- A CronJob whose Jobs are always running holds the previous user for as long as they run.

A second token set while the previous rotation still drains waits for it: never more than two users at a time. Edit or
delete neither root during a rotation: an edit of a generation root is reported like any other
(`status.credentialDrift`).

## Upgrading an existing install

### Upgrading from 0.3.89 or earlier: RabbitMQ 3.10 to 4.x

RabbitMQ 3.10 cannot be updated to 4.x in place. The update starts a new, empty broker and removes the old one, so it
needs your agreement: without it the update is refused, **nothing changes**, and the message is on the Openstack
resource's `Ready` condition.

- **Lost:** requests between OpenStack services that are under way at that moment. A server, volume or network being
  created or deleted then can stay unfinished; delete it and repeat. Usage notifications of about the last minute.
- **Not touched:** running servers, networks, volumes, and the database.
- **For some minutes** creating and changing things fails, until every service has restarted. Reading keeps working.

**Going forward:**
1. Choose a time when nothing is being created.
2. Set the new version, then agree:
   ```yaml
   messaging:
     replaceBroker: true
   ```
   An older version does not know this field and drops it, so set it once the new version is in place.
3. When every component is Ready, `replaceBroker` has no effect any more and can stay or go.

From 0.3.35 or earlier, go to 0.3.89 first (`hack/migrate-to-pvc.py`, below), and from there to the new version.

**Going back:** remove `messaging.replaceBroker` and set the previous version. The old broker starts again on its own
volume, `rabbitmq-data-rabbitmq-rabbitmq-0`, which the update does not touch. The same interruption applies.

**Going forward a second time** is refused while the 4.x volumes of the first time exist, because their queues can hold
requests of that time, which the services would then carry out. Delete them first:
```bash
kubectl -n openstack get pvc -o name | grep rabbitmq-data-openstack-rabbitmq | xargs kubectl -n openstack delete
```

**When you will not go back:** delete the old volume, `rabbitmq-data-rabbitmq-rabbitmq-0`.

If your `componentValues` set `rabbit_ha_queues: true`, or `endpoints.oslo_messaging.statefulset`, for any component,
remove them first: both are refused. A client of your own that reads RabbitMQ at `rabbitmq.openstack.svc` has to use
`openstack-rabbitmq.openstack.svc`.

Bumping the blueprint version on a running install is one `kubectl apply` of the new
`CompositionDefinition`, and the orchestrator rolls the components forward. Two things about
that upgrade are worth knowing before you do it, because both of them are silent.

### Upgrading to 0.3.53 or later: install ESO first, and the Keystone admin password rotates

From 0.3.52 the orchestrator generates the Keystone admin password once per install, with an
External Secrets Operator `Password` generator, instead of using OpenStack-Helm's published
default (#228). Install ESO (the `helm upgrade --install external-secrets` step above) **before**
applying the new `CompositionDefinition`; without its CRDs the orchestrator refuses to render
and says why on its status, and the install stays on the previous release.

The upgrade rotates the password; nothing is left on the default:
- `openstack-credential-identity-admin` in the install's namespace holds the generated value. Never
  delete it: the generator would produce a new value no service accepts (it carries
  `helm.sh/resource-policy: keep` so an upgrade cannot remove it).
- Every `<component>-keystone-admin` Secret keeps its name and keys and is now written by an
  `ExternalSecret` from that root, so nothing has to be reconfigured. Measured on ESO 2.14.0:
  during the upgrade the name is absent for about 13 ms.
- **Readers outside the blueprint must pick up the new password.** openstack-keystone-operator-kog
  0.4.1 and later (`authBridge.openrcSecret: keystone-keystone-admin`) re-reads the Secret by itself:
  measured on a 0.3.51 → 0.3.53 rotation, it switched to the new credentials 63 s after ESO wrote
  the Secret, without a restart and without a single failed token request. Any other process that
  read the Secret only when it started (through `envFrom`), including that KOG before 0.4.1, keeps
  the old password and gets 401 until it restarts:
  `kubectl -n openstack rollout restart deployment <its deployment>`.
- **Use 0.3.53 or later, not 0.3.52.** keystone.conf locks an account for 30 minutes after five
  failed logins. On 0.3.52 such a stale reader locked the admin account for everyone, again every
  30 minutes, and component upgrades that needed it waited (measured: Glance's hooks waited 34
  minutes, and the correct new password got 401 while locked). From 0.3.53 the keystone chart
  exempts the admin user from lockout (`ignore_lockout_failure_attempts`, set by `db-sync` before
  `bootstrap` resets the password), so a stale reader gets 401 without locking anyone else out. The
  password is 32 random characters, so brute force is not what the lockout would stop; human and
  federated users keep it.
- Keystone's `db-sync` hook runs `keystone-manage bootstrap` with the new value, which resets the
  admin user's password without needing the old one.
- A rollback across this upgrade fails without changing anything and the next reconcile moves
  forward again; the generated password stays.

### Upgrading to 0.3.56 or later: the MariaDB root password rotates

From 0.3.56 the MariaDB root password is generated per install too (`openstack-credential-oslo-db-admin`,
the same ESO mechanism as the Keystone admin password above). On the upgrade that ships it:
- every component's `<component>-db-admin` Secret keeps its name and key (`DB_CONNECTION`), now
  written by an `ExternalSecret` with the generated password in the URL;
- the MariaDB server reads root from `mariadb-dbadmin-generated` and its client config from
  `mariadb-secrets-generated`, so its pod spec changes and the server restarts once. On that start
  MariaDB's own start script re-creates `root` with the new password (`CREATE OR REPLACE USER` from an
  init file), which needs no old password;
- anything outside the blueprint that connects as MariaDB root with the old password gets refused
  from then on and must read the new value from `openstack-credential-oslo-db-admin`. Never delete
  that Secret.

### Upgrading to 0.3.57 or later: RabbitMQ's passwords and Erlang cookie rotate

From 0.3.57 three more RabbitMQ credentials are generated per install, using the same ESO mechanism.
Each was OpenStack-Helm's published default:
- `openstack-credential-oslo-messaging-admin` and `openstack-credential-oslo-messaging-guest`, the
  passwords of RabbitMQ's two users. Both carry the `administrator` tag, and the guest user is not
  restricted to loopback (`loopback_users.guest: false`).
- `openstack-credential-oslo-messaging-erlang-cookie`, the Erlang distribution cookie. Whoever holds
  it gets a remote shell on the RabbitMQ node.

On the upgrade that ships it:
- every component's `<component>-rabbitmq-admin` Secret keeps its name and keys (`RABBITMQ_CONNECTION`,
  and `TRANSPORT_URL` where the chart has it). It is now written by an `ExternalSecret` with the
  generated password in each URL. The components' `rabbit-init` jobs read it to create their own
  RabbitMQ users;
- the RabbitMQ server reads both passwords from `rabbitmq-admin-user-generated` and its cookie from
  `rabbitmq-erlang-cookie-generated`, so its pod spec changes and the server restarts once. On that
  start its init container writes both users, with the new password hashes, into the definitions file
  the server loads at boot, which needs no old password;
- **with more than one RabbitMQ replica, use 0.3.58 or later, not 0.3.57.** Every node must hold the
  same cookie, and a rolling restart would start a node that its peers refuse, so the cookie only
  changes on a single node:
  - while more than one replica is wanted, the rabbitmq render is refused. The reason is written to
    the rabbitmq component's status (`ChartRenderable False`);
  - set `componentValues.rabbitmq.pod.replicas.server: 1`. The chart first scales to one node, still
    on the old cookie, then rotates the cookie on that node;
  - set the replicas back afterwards: new nodes join with the new cookie.

  On 0.3.57 the refusal also blocked the scale-down, so replicas 1 never took effect (measured: the
  StatefulSet stayed at 2 nodes). If you are stuck there, upgrade to 0.3.58. The blueprint's
  default is 1 replica, which is not affected;
- the cluster-wait Job and the test Pod read the admin connection URL from that Secret. Upstream puts
  it in their pod specs, password included, as a literal env value;
- anything outside the blueprint that logs in to RabbitMQ as `rabbitmq` or `guest` with the old
  password is refused from then on. It must read the new value from the matching root Secret. Never
  delete those Secrets.

### Upgrading to 0.3.58 or later: MariaDB's other users rotate

From 0.3.58 MariaDB's three other built-in users get generated passwords, using the same ESO mechanism
as root:
- `openstack-credential-oslo-db-audit`: the `audit` user can `SELECT` every database (Keystone's
  included) from any pod;
- `openstack-credential-oslo-db-sst`: the Galera state-transfer user. Its password was also written
  in plain text into the `mariadb-etc` ConfigMap (`wsrep_sst_auth`);
- `openstack-credential-oslo-db-exporter`: the mysqld-exporter user, which exists only with
  `monitoring.prometheus.enabled`.

On the upgrade that ships it:
- the MariaDB server reads them from `mariadb-dbsst-generated` and `mariadb-dbaudit-generated`, so its
  pod spec changes and it restarts once. On that start MariaDB's start script re-creates `sst` and
  `audit` with the new passwords (`CREATE OR REPLACE USER` from an init file);
- `wsrep_sst_auth` is no longer in the ConfigMap, in either mode. It is a drop-in,
  `/etc/mysql/conf.d/10-sst-auth.cnf`, taken from the sst Secret. If you override
  `conf.database.00_base` with your own `wsrep_sst_auth`, the drop-in is read after it and wins;
- with monitoring on, the exporter's create-user Job, an upgrade hook, re-creates the user from
  `mysql-exporter-generated`, and the exporter sidecar reads the same Secret;
- anything outside the blueprint that logs in as `audit` or `exporter` with the old password is
  refused from then on. Never delete the root Secrets.

0.3.58 also removes RabbitMQ's `guest` user. Upstream's definitions file declared it, an
administrator reachable from any pod, so RabbitMQ re-created it on every boot. It then lived until
the next component upgrade's rabbit-init deleted it. Measured on 0.3.56: created at boot, deleted
8 minutes later by the first rabbit-init. Nothing uses it, so the file no longer declares it.
`openstack-credential-oslo-messaging-guest`, generated by 0.3.57, is no longer read. It stays in
place; never delete it.

### Upgrading to 0.3.60 or later: each service's memcache secret key rotates

From 0.3.60 every service that validates tokens with keystonemiddleware gets its own generated
`memcache_secret_key`: `openstack-credential-memcache-<service>`, one per service, for 24 services.
keystonemiddleware caches token-validation results in memcached, which has no authentication and is
reachable from any pod. With `memcache_security_strategy = ENCRYPT` the entries are protected by
that key, so the published key let anyone forge a "this token is valid" entry for that service.

On the upgrade that ships it:
- the key is no longer in any service's rendered config. It arrives as a drop-in,
  `/etc/<service>/<service>.conf.d/80-memcache-secret-key.conf`, from an ExternalSecret
  `<service>-memcache-secret-key`. Swift's proxy now loads `/etc/swift/proxy-server.conf.d/`, whose
  `[filter:authtoken]` drop-in carries it;
- cloudkitty, cyborg, ironic and masakari now set `memcache_security_strategy = ENCRYPT`. They had
  no strategy, so their token cache was unprotected whatever the key;
- the pods that read a service's config restart once, because their spec gains the drop-in. Cached
  token validations made under the old key are simply missed and validated again.
- ceilometer and freezer declared a key but never used one, so nothing changes for them.

### Upgrading to 0.3.61 or later: the metadata proxy secret and Horizon's SECRET_KEY rotate

From 0.3.61 two shared secrets are generated per install:
- `openstack-credential-metadata-proxy-shared-secret`. Neutron's metadata agents sign each instance's
  metadata request with it, and nova-api-metadata trusts what verifies. With the published value
  (`password`), any pod could forge a metadata request for any instance and read its user-data, keys
  and vendor data. Nova (`[neutron]`) and every neutron metadata agent (`[DEFAULT]`, OVS or OVN) read
  it from a drop-in, `81-metadata-proxy.conf`, in their `conf.d` directory;
- `openstack-credential-horizon-secret-key`. Django signs Horizon's session cookies and CSRF tokens
  with it, so the published value let anyone forge a session. **Use 0.3.62 or later for this one.**
  0.3.61 delivered it as a `local_settings.d` snippet that Horizon never executes. With no key in
  `local_settings`, each Horizon pod generated its own random key in `/tmp`. Measured: the
  published key was no longer used, but neither was the generated one, and sessions broke on every
  pod restart and across replicas. From 0.3.62, `local_settings` reads the key from the mounted
  generated Secret (`/etc/openstack-dashboard/krateo-secret-key/secret_key`).

On the upgrade, **every Horizon user is signed out once**: sessions signed with the old key are
rejected. Nova's metadata API and the metadata agents restart with the new secret together, and
instances keep reading their metadata.

### Upgrading to 0.3.63 or later: the compute service users rotate

Every OpenStack service authenticates to Keystone as its own service user. In this blueprint each
consumer has its own Keystone username: nova reaches neutron as `nova_neutron`, cinder reaches nova
as `cinder_nova`. Each chart's ks-user Job creates those users. All of them used OpenStack-Helm's
published password.

From 0.3.63, 30 of them are generated per install, one `openstack-credential-identity-user-<username>`
each:
- nova's, neutron's, cinder's and placement's users, and the cross-service ones (`nova_neutron`,
  `neutron_nova`, `nova_cinder`, ...);
- the service-token users (`*_service_user`), blazar and zaqar;
- every chart's `test` user. That is the password in its openrc Secret: no Job creates test users in
  Keystone (they are for `helm test`).

**Upgrade to 0.3.64, not 0.3.63.** On 0.3.63:
- the ks-user Jobs set the new passwords **after** the upgrade (a post-upgrade hook);
- nova, neutron and placement never restarted. Their `<service>-ks-etc` Secret kept its name, and
  nothing in their pod templates changed with its content.

The processes kept the old password, failed authentication five times, and Keystone's failed-login
lockout locked `nova`, `neutron` and `placement` for 30 minutes. Their APIs answered 503 until the
lockout expired and the pods were restarted (measured on GKE,
[#228](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/228)).

From 0.3.64:
- **each user's password changes in Keystone before its readers restart.** A user whose password comes
  from the umbrella is set by `<service>-ks-user`, a **pre-upgrade** hook. A pre-upgrade hook runs
  before the release's resources are applied, so that Job reads nothing the release renders:
  - its script is inline, not the previous revision's `<service>-bin`;
  - the user's fields come from values, and the password from the umbrella's Secret.

  Users still set from values keep OpenStack-Helm's post-upgrade Job, named
  `<service>-ks-user-values` when a chart has both kinds;
- **service users are exempt from the lockout.** That Job runs
  `openstack user set --ignore-lockout-failure-attempts` before it sets the password, so a pod still
  holding the old value fails without locking the user;
- **every reader restarts.** Each workload that reads `<service>-ks-etc` or the keystone openrc carries
  a hash of it in its pod template (`secret-ks-etc-hash`, `secret-keystone-hash`). The upgrade to
  0.3.64 restarts those 22 workloads of nova, cinder, neutron, placement, blazar, cloudkitty and zaqar
  once.

Cyborg reads `nova` and `placement` from its `cyborg-identity-*` drop-ins. Five usernames are read by
more than one chart: `nova`, `placement` (cyborg), `glance`, `neutron-test` and `test`.

If an install is already on 0.3.63 with locked users, upgrade to 0.3.64. Its Job exempts every
rotated user, so a locked user authenticates again as soon as its pods hold the new password.

### Upgrading to the next release: the other 25 service users rotate

> **From 0.3.67.** 0.3.65 shipped this and is broken (watcher's decision engine, ceilometer's upgrade), and so is
> 0.3.66 (barbican's db-sync); see the warnings in the install block. Upgrade from 0.3.64 straight to 0.3.67.

The release after 0.3.64 generates the remaining service users' passwords the same way, one
`openstack-credential-identity-user-<username>` each:

> aodh, barbican, ceilometer, cinder_swift, cloudkitty, cyborg, designate, freezer, glance, gnocchi, heat,
> heat-domain, heat-trust, ironic, magnum, magnum-domain, manila, masakari, mistral, octavia, skyline,
> swift, tacker, trove, watcher

After it, no service user keeps OpenStack-Helm's published password.

How each reader gets its password:
- **Main oslo.config file.** Each chart gets one drop-in, `<chart>-identity`
  (`/etc/<project>/<project>.conf.d/85-identity.conf`). It holds every rotated user's option from that
  chart's main config: `[keystone_authtoken] password`, `[service_credentials]`, `[nova]`, `[glance]`
  and the like. It also covers the options with other names:
  - heat's `stack_domain_admin_password` and `[trustee]`;
  - magnum's `trustee_domain_admin_password`;
  - cloudkitty's and masakari's `os_privileged_user_password`;
  - cinder's `backup_swift_key`.

  masakari's monitors read the same file from `/etc/masakarimonitors/masakarimonitors.conf.d/`.
- **Files that are not oslo.config drop-ins.** Two files are rendered whole by an ExternalSecret and
  mounted at the same path:
  - glance's `swift-store.conf`, from `glance-swift-store`;
  - skyline's `skyline.yaml`, from `skyline-config`.
- **swift's proxy** loads `proxy-server.conf.d/` once any drop-in exists, the memcache key or this one.
- **heat's and magnum's stack users** (domain-scoped) get an ExternalSecret openrc. Their domain ks-user
  Jobs rotate pre-upgrade with the lockout exemption, like the other ks-user Jobs.

The upgrade restarts every reader of a rotated user once.


Three checks keep this true:
- `hack/identity-users.yaml` records which chart reads which username. The credentials gate
  re-renders every chart and fails if that map is stale;
- check 17 fails unless every rotated user's ks-user Job is pre-upgrade and reads only its root;
- check 18 fails unless every reader's pod template changes when that one user's reference is
  applied.

### barbican's key-encryption key (#319)

Since OpenStack 2026.1 barbican's `[simple_crypto_plugin] kek` has no default: without one the plugin cannot start and
every `POST /v1/secrets` answers 500. The umbrella generates one per install when barbican is selected:
`openstack-credential-barbican-simple-crypto-kek`, a 32 character alphanumeric root. Barbican's API and its Jobs
read its base64 (a valid Fernet key) from a drop-in, `83-simple-crypto-kek.conf`, in `/etc/barbican/barbican.conf.d/`.
- **Never delete or replace this root.** Every secret barbican stores is wrapped with it; without it they are unreadable.
  It is not part of `rotate` (only `oslo-messaging-<service>` ids are), and a hand edit is reported on
  `status.credentialDrift` and reaches no running pod.
- Do not set `componentValues.barbican.conf.barbican.simple_crypto_plugin.kek`: it would replace the generated key, so the chart
  refuses it. An install that has used its own key from the first day sets `componentValues.barbican.conf.simple_crypto_own_kek:
  true` beside it, keeps that key and gets no second one. With that switch a missing or malformed key is refused.
- Another secret store plugin (`conf.barbican.secretstore` / `conf.barbican.crypto` without `store_crypto` and
  `simple_crypto`) is left alone: no kek is delivered.

### Upgrading to 0.3.67 or later: zaqar's signed-URL key and manila's service-instance key

From 0.3.67 two more secrets are generated per install:
- `openstack-credential-zaqar-signed-url-secret-key`. zaqar signs pre-signed queue URLs with it
  (`[signed_url] secret_key`). The chart published `SOMELONGSECRETKEY`. zaqar reads the generated key
  from a drop-in, `82-signed-url.conf`, in `/etc/zaqar/zaqar.conf.d/`. URLs signed before the upgrade
  stop verifying.
- `openstack-credential-manila-service-instance-ssh-key`, an SSH key pair from ESO's `SSHKey`
  generator. manila's generic driver now logs in to its service VMs (the share servers) with this
  key. It no longer uses `service_instance_password` (published: `manila`). It is not a generated
  password because the stock manila-service-image has user `manila` with password `manila` built in,
  so a generated password would lock manila out. manila-share mounts the key pair at
  `/etc/manila/service-instance-ssh/`. `[generic]` points `path_to_private_key` and
  `path_to_public_key` there. manila imports the public key as the Nova keypair `manila-service`, and
  each new service VM gets it through cloud-init. The image's password login is no longer used.

  **Replace share servers created before the upgrade.** They were booted without this key, so manila
  can no longer log in to manage them. They also still accept the published `manila`/`manila` login
  from anything that reaches the service network, which no setting on manila's side can change.
  Migrate their shares to new share servers, which boot with the key (`openstack share migration
  start`, or recreate the shares), then delete the old servers. An install with no generic-driver
  shares has nothing to do.

The ESO generators now include `SSHKey`, so the orchestrator also requires the
`sshkeys.generators.external-secrets.io` CRD. ESO 2.14.0, the version installed above, ships it.

blazar's physical-host plugin calls Nova as the `blazar` user. Up to 0.3.66 it still sent
OpenStack-Helm's published password (`[physical_host_plugin] blazar_password`), even though that user
has been generated since 0.3.63. From 0.3.67 it reads the generated password from
`91-physical-host-password.conf`.

### Upgrading to 0.3.68 or later: each service's MariaDB password rotates

From 0.3.68 every service's own MariaDB user gets a generated password:
`openstack-credential-oslo-db-<user>`, one per MariaDB username, for 28 users (aodh, barbican, blazar,
cinder, cloudkitty, cyborg, designate, freezer, glance, gnocchi, heat, horizon, ironic, keystone, magnum,
manila, masakari, mistral, neutron, nova, octavia, placement, powerdns, skyline, tacker, trove, watcher,
zaqar). Each user's password was OpenStack-Helm's published default (`password`), so any pod that reached
MariaDB could log in as any service and read or change its database.

One username is one MariaDB account (`'<user>'@'%'`), so it gets one root. nova's three databases
(`[database]`, `[api_database]`, `[cell0_database]`) and octavia's taskflow persistence database log in as the
same account, so the umbrella passes the same root at each of those keys (`extraPaths`). A chart refuses two
different references for one username.

On the upgrade that ships it:
- no service's rendered config carries a database URL any more. The URLs (`[database] connection` and its
  siblings, gnocchi's `[indexer] url`, designate's `[storage:sqlalchemy] connection`, masakari's
  `[taskflow] connection`, octavia's `[task_flow] persistence_connection`, zaqar's management store `uri`)
  arrive as a drop-in, `87-db-connection.conf` in the config's `.conf.d`, from an ExternalSecret
  `<service>-db-connection`. The password in it is URL-quoted. It reaches only the programs that use the database:
  nova's computes read `nova-compute.conf`, which has no database, and neutron's agents (OVS, DHCP, L3, metadata,
  OVN and the others) reach neutron-server over RPC, so they no longer hold the password at all. In neutron only
  neutron-server, the RPC server, db-sync, db-init, db-drop and the OVN database sync receive it
  (`hack/db-readers.yaml` records the measurement);
- `<service>-db-user` and nova's and octavia's sibling Secrets (`DB_CONNECTION`) become ExternalSecrets
  reading the same root;
- nova's cell mappings (`nova_api.cell_mappings`) no longer store a password. db-sync writes each cell's database
  and transport URL as a template, `{scheme}://{username}:{password}@{hostname}:{port}/{path}` (cell0: the same
  server and user, database `nova_cell0`), which every nova process formats from its own `[database] connection`
  and `[DEFAULT] transport_url`. With literal URLs, a nova pod that started before db-sync rewrote them kept the old
  password until it exited: nova caches each cell's connections per process. Existing mappings are rewritten on the
  upgrade;
- Horizon reads its database password from a file, `/etc/openstack-dashboard/krateo-db-password/password`,
  the way it reads `SECRET_KEY`. skyline's `skyline.yaml` is rendered by `skyline-config` with both its
  Keystone and its MariaDB password from their roots. powerdns reads its password from `powerdns-db-user`
  only;
- each chart's db-init now runs `ALTER USER '<user>'@'%' IDENTIFIED BY ...` after `CREATE USER IF NOT EXISTS`.
  Without it the generated password never reached MariaDB: `CREATE USER IF NOT EXISTS` leaves an existing
  user as it was. db-init and db-drop also read the config's `.conf.d`, where the URL now is;
- a literal URL in values (`conf.<service>.database.connection` and the other options above, skyline's
  `conf.skyline.default.database_url`, powerdns's `conf.pdns.gmysql-password`, a Horizon `local_settings`
  template without the stock `'PASSWORD'` line) is refused together with the reference: it would carry a
  password, and it would be replaced silently.

The rotation has a short window. MariaDB has no dual password, and db-init is a post-upgrade hook, so a pod
started with the new password can be refused until its chart's db-init has run `ALTER USER`, and a pod still
running with the old one is refused from then until it is replaced. That window is bounded by the rollout: no
reader keeps a password anywhere else (nova's cell mappings are templates of each pod's own config), so once every
pod runs the new configuration, nothing logs in with the old password. It happens on the upgrade that moves a user
to its root, and not again: the generated value is stable afterwards. MariaDB has no failed-login lockout (an access
denied does not count toward `max_connect_errors`), so no account is locked by it. Anything outside the
blueprint that logs in as a service's MariaDB user with the old password is refused from then on. It must
read the new value from the matching root Secret. Never delete or edit those Secrets: either regenerates the value ("Editing or deleting a root Secret").

### Upgrading to 0.3.69 or later: each service's RabbitMQ password rotates

From 0.3.69 every service's own RabbitMQ user gets a generated password:
`openstack-credential-oslo-messaging-<user>`, one per RabbitMQ username, for 22 users (aodh, barbican, blazar,
ceilometer, cinder, cloudkitty, cyborg, designate, glance, heat, ironic, keystone, magnum, manila, masakari, mistral,
neutron, nova, octavia, tacker, trove, watcher). Each was OpenStack-Helm's published default (`password`), so any pod
that reached RabbitMQ could log in to a service's vhost and read or inject its RPC messages. This is the last tier of
#228. Each username is rendered by its own chart only (measured, `hack/mq-users.yaml`): the notification consumers
read other services' vhosts as the RabbitMQ administrator, not as their users, so each root reaches one chart.

On the upgrade that ships it:
- no service's rendered config carries a RabbitMQ URL any more. `[DEFAULT] transport_url` (and
  `[oslo_messaging_notifications] transport_url` in blazar, ceilometer and tacker) arrive as a drop-in,
  `88-transport.conf` in the config's `.conf.d`, from an ExternalSecret `<service>-transport`, with every host's
  password URL-quoted. It reaches only the programs that send or receive over RabbitMQ, measured per program from
  their source (`hack/mq-readers.yaml`): the services and RPC agents do; the database Jobs, the bootstrap Jobs, the
  cleanup CronJobs, neutron's netns-cleanup and OVN agents and octavia's health-manager, housekeeping and driver-agent
  never connect and no longer hold the password. nova's Jobs keep it: nova-manage builds a transport, and the cell
  mapping templates are formatted from it;
- neutron's agent health probes now also read `neutron.conf.d` (`--config-dir`). They parse the config without a
  project, so without it they would find no transport URL and report healthy without checking the agent's queue;
- `<service>-rabbitmq-user` (`RABBITMQ_CONNECTION`, read by rabbit-init) becomes an ExternalSecret reading the same
  root;
- rabbit-init's `rabbitmqadmin declare user` is an HTTP PUT of the user, which creates it or replaces it, so it sets
  the generated password on the existing user. Measured on the chart's `rabbitmq:3.13-management` image: run twice
  with two passwords, the second is accepted and the first refused. No script change was needed;
- a literal `conf.<service>.DEFAULT.transport_url` (or the notifications one) in values is refused together with the
  reference: it would carry the password, and it would be replaced silently.

glance and keystone also get a root, although neither runs rabbit-init (`manifests.job_rabbit_init: false`) and both
ship the `noop` notification driver: their configs carried the published password in a URL for a user that does not
exist, and a driver set through componentValues would use it.

The rotation window has the same shape as 0.3.68's MariaDB one. rabbit-init is a post-upgrade hook, so a pod started
with the new password is refused until its chart's rabbit-init has run, and retries. RabbitMQ authenticates only when
a connection opens, so a pod still running with the old password keeps its open connections; a reconnect with the old
password is refused until the pod is replaced. RabbitMQ has no failed-login lockout. Anything outside the blueprint that
logs in as a service's RabbitMQ user must read the new value from the matching root Secret. Never delete or edit those Secrets: either regenerates the value ("Editing or deleting a root Secret").

ceilometer's notification agent now consumes only the vhosts that exist (#285). It had a fixed list of seven
(ceilometer, cinder, glance, nova, keystone, neutron, heat), and oslo.messaging retries a missing vhost forever: on a
full-strict install, where cinder is not selected and glance and keystone create no vhost, it consumed no
notifications at all. The umbrella now passes ceilometer `conf.notification_vhosts`: the vhosts of that list that a
selected component's rabbit-init creates (full-strict: ceilometer, nova, neutron, heat; full: cinder too). It follows
each component's own `componentValues`: `manifests.job_rabbit_init: false` drops that component's vhost, `true` adds
glance's (keystone's needs `manifests.secret_rabbitmq: true` as well: its chart ships the Secret its rabbit-init
reads switched off), and an `endpoints.oslo_messaging.path` override is consumed under its new name. An explicit
`componentValues.ceilometer.conf.notification_vhosts` still wins.

### Upgrading to 0.3.71 or later: bootstrap uploads each image once, and new image stores get 10 GiB

Measured on GKE (0.3.68 → 0.3.70, #295): manila's bootstrap ran while glance-api was rolling. Its `image show || create`
read "glance unreachable" as "image missing" and uploaded a second 952 MB `manila-service-image`. glance accepts two
images with one name. The 2 GiB `glance-images` store filled, glance-api went unready (its free-space floor, #163), and
glance, manila and nova never became Ready.

**Bootstrap.**
- glance's, manila's and ironic's bootstrap now count the images of each name with
  `openstack image list --name <name>`. If glance doesn't answer, the script fails and the Job retries; a failed lookup is
  never read as "absent". An image is uploaded only when glance answered with none.
- With two or more already there, nothing is uploaded and the Job logs it. Delete the extras yourself.
- ironic's cleaning-network Job does the same for its neutron network, which neutron also accepts twice under one name.
- `hack/validate-bootstrap-idempotent.py` fails any rendered script whose failed lookup leads to creating a resource
  whose API accepts a duplicate name. It also runs each image bootstrap against a stand-in `openstack`: glance
  unreachable, no image, one image, two images.

**The store.**
- A new install's `glance-images` claim requests 10Gi (`volume.defaultSize`); it was 2Gi.
- An existing claim keeps its size on every upgrade. The chart owns the claim (helm renders it, and `keep_pvc` keeps it
  on uninstall). It reads the live claim and renders that claim's own request, so no upgrade patches a claim you didn't
  ask to change. A StorageClass that can't expand, such as kind's local-path, therefore can't make an upgrade fail.
  An install created at 2Gi stays at 2Gi until you grow it.

**To grow an existing store**, first check that its StorageClass allows expansion:

```sh
kubectl -n openstack get pvc glance-images -o jsonpath='{.spec.storageClassName}{"\n"}'
kubectl get storageclass <that class> -o jsonpath='{.allowVolumeExpansion}{"\n"}'   # must print true
```

Then set `componentValues.glance.volume.size`, for example `10Gi`.
- The claim is raised to that size, never below its current request, because a claim cannot shrink.
- The value is the user's alone (empty by default), so the chart can tell a request from a default.
- If the class doesn't allow expansion, the API server refuses the patch ("only dynamically provisioned pvc can be
  resized and the storageclass that provisions the pvc must support resize") and glance's upgrade fails. Unset the value
  to recover.
- kind's default class, `standard` (`rancher.io/local-path`), sets no `allowVolumeExpansion`. That was read from its
  manifest in `kindest/node:v1.36.4`. local-path doesn't enforce the size anyway.
- The chart can't read the StorageClass itself: StorageClasses are cluster-scoped, and a lookup the render identity is
  refused would fail every render.

`hack/validate-glance-store.py` renders each case against a stand-in live claim:

| Case | Claim requests |
|---|---|
| new | 10Gi |
| live 2Gi | 2Gi |
| live 2Gi, `size: 10Gi` | 10Gi |
| live 20Gi, `size: 10Gi` | 20Gi |
| a size that isn't a quantity | refused |

### Upgrading to 0.3.74 or later: MariaDB and RabbitMQ restart once

The first upgrade to 0.3.74 restarts the MariaDB server and the RabbitMQ server once each, on every install. Each runs
one replica, so expect a short outage of what needs them. Measured on GKE upgrading 0.3.71 (r074): the RabbitMQ pod
was down for about 40 s (terminating to Ready, 18:33:24-18:34:01Z) and the MariaDB pod for about 70 s
(18:34:27-18:35:34Z); Keystone's token API failed for about 2 minutes around the MariaDB restart. The upgrade's own
Keystone-user Jobs retry until it is back. Nothing has to be done afterwards.

Why each pod template changes (a field-by-field render diff of 0.3.71 against this release):
- **MariaDB server:**
  - its dbadmin, sst and dbaudit credential ExternalSecrets changed from an hourly refresh to
    `refreshPolicy: OnChange` (#422), and the pod template carries a hash of each of those manifests;
  - `configmap-bin-hash` changed. It was the hash of the whole `mariadb-bin` ConfigMap, which also holds scripts the
    server never runs, and 0.3.74 changed one of them, the controller's `mariadb_controller.py` (#335). Since #445 the
    server hashes only the keys it mounts (`start.py`, `stop.sh`, `health.sh`), so later changes to the controller's,
    the test pod's or the Jobs' scripts no longer restart the database; the new value is itself part of this one
    restart. `hack/validate-mariadb-bin-hash.py` checks it.
- **RabbitMQ server:** the hashes of its admin and Erlang-cookie ExternalSecrets changed (#422, as above), and its
  `rabbitmq-password` init container's image moved to the dated tag `2026.1-ubuntu_noble-20261117` (#343).
- **Plan for it:** upgrade when a few minutes without the database and the message queue are acceptable.

### Upgrading: a component that leaves the selection is removed from Keystone

When a component leaves the selection, the umbrella removes what it registered:
- **When it applies:** an upgrade that drops it (0.3.74's full-strict drops manila), or your own change of `profile` or
  `enabled`.
- **Why it's needed:** `helm uninstall` of the removed component runs its OLD chart's hooks, which never did this. Its
  catalog entries outlived it and pointed at a deleted Service. On the 0.3.71 -> 0.3.74 upgrade, that kept Skyline,
  and with it the umbrella, from ever going Ready (#444).
- **How it works:** on every reconcile the umbrella looks up, by name, the component's Composition and every Service its
  chart renders.
  - While any of them exists, the component is still being removed. Nothing is deregistered, and the ConfigMap
    `openstack-deregistration-pending` names what is still there.
  - Once none exists, the component is handed to keystone as `krateo.deregister`. That changes keystone's values, so
    keystone is upgraded, and its hook Job `keystone-deregister` deletes the component's Keystone services, with their
    endpoints, and its leftover hook Jobs and their pods.
  - Nothing is remembered between reconciles, so the order in which the removal and keystone's upgrade happen doesn't
    matter, and deleting what is already gone is a no-op.
  - Selecting a component takes it back out of `krateo.deregister`. So any change of the selection, including
    `monitoring.enabled`, upgrades keystone once and runs its hooks again. Its pods don't restart: `krateo.deregister`
    reaches only the hook Job.
- **What is deleted:**
  - only a service whose type AND name are what the component registers. The list is derived from the charts' own
    ks-service Jobs;
  - never a type a selected component registers. A service you created by hand with the same type and another name is
    kept, and the Job's log names it;
  - only hook Jobs labelled with the component's `application` name.
- **A component you run on its own is left alone:** if you run, say, Manila's standalone Composition next to the
  umbrella with manila not selected, its `manila-api` Service exists, so it stays listed in
  `openstack-deregistration-pending` and its catalog entries are never deleted.
- **Nothing to do on upgrade:** the first upgrade to this release removes what earlier removals left.
- **A pinned keystone gets nothing:** a keystone Composition whose migration is not approved (`Paused`, or `Manual`
  without the annotation, above) is read through its origin schema. It never receives `krateo.deregister`, so nothing
  is deregistered. Approve its migration, or delete the service by hand: `openstack service delete <id>`.

**Skyline no longer depends on every catalog endpoint resolving.** Its nginx used to refuse to start when any catalog
host did not resolve. Now each endpoint location resolves per request through the cluster DNS, so a dead endpoint
answers that location with 502 and the dashboard still serves. Upstream divergence `skyline-444`;
`hack/validate-skyline-nginx.py` runs `nginx -t` on upstream's own template before and after.

### Upgrading: a standalone Cinder Composition must choose its storage backend

From #308 step 4, cinder's chart default for `krateo.storageBackend` is `none`, which refuses to render, instead of
`unmanaged`, upstream's `rbd1` wiring (#196).

- **Through the Openstack Composition: nothing to do.** The umbrella always passes `storage.backend` (`none` by
  default) and refuses a `componentValues` override, so cinder never renders at its chart default.
- **A standalone `Cinder` Composition** (created from the Cinder CompositionDefinition, without the umbrella) whose
  spec does not set `krateo.storageBackend` refuses at its next render after the upgrade, naming the key. Its render
  fails before any helm upgrade, so the release stays at its previous revision until the spec chooses. Set it
  **before** upgrading:
  - `krateo.storageBackend: unmanaged` keeps upstream's wiring exactly: you provide the ConfigMap `ceph-etc` and the
    Secrets `pvc-ceph-client-key` (which holds Ceph's `client.admin`) and `cinder-volume-rbd-keyring`;
  - or `krateo.storageBackend: ceph-external` with `krateo.ceph.keyringFrom` and `krateo.ceph.monHostFrom`, each a
    reference (`store`, `secret`, `key`) to a Secret holding the cinder user's key and the monitors' `mon_host`.

Before this change, such a Composition with no `krateo.storageBackend` rendered upstream's wiring silently, which works
only when those three objects exist; otherwise cinder-volume waited in `Init` forever.

### Components follow the umbrella's version

The orchestrator registers every component `CompositionDefinition` at its own chart version
(`.Chart.Version`, stamped from the tag), and that is the only input. **Up to 0.3.37 it was a
value, `chartVersion`, and that broke every upgrade.** Its `values.schema.json` default becomes
the generated CRD's default, and the API server writes a default into the object when the object
is created. So a Composition created at 0.3.34 held `spec.chartVersion: 0.3.34` as if someone had
typed it, and every later umbrella re-rendered its components at 0.3.34. Measured on GKE,
upgrading 0.3.34 to 0.3.36:
- the umbrella's Helm release moved to `openstack-0.3.36`;
- all 33 component definitions stayed at `spec.chart.version: 0.3.34`;
- the new `powerdns` was registered at 0.3.34, a chart that was never published, so it could
  never sync ([#179](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/179)).

From 0.3.38 there is no such value, so a stored object cannot choose the version. A Composition
created by an earlier release still carries `spec.chartVersion`; it is accepted and ignored.
`hack/validate-component-version-follows-chart.py` renders the chart with exactly that stale
spec and fails unless every component lands at the umbrella's version. It also refuses any
release-stamped placeholder in a schema `default` anywhere in the repo, because a stamped default
is frozen the same way.

To see whether an install is affected, compare the two:

```sh
helm -n openstack list --filter '^openstack'                      # the umbrella's chart version
kubectl -n openstack get compositiondefinitions \
  -o custom-columns='NAME:.metadata.name,VER:.spec.chart.version'  # each component's
```

### Jobs run as Helm hooks, so an upgrade can change them

A Job's pod template is immutable, and Krateo's composition-dynamic-controller patches a plain
Job in place. **Up to 0.3.40 every Job was plain, so any release that changed one failed that
component's upgrade**, and an image bump is enough. Measured on GKE upgrading 0.3.39 to 0.3.40:
`cannot patch "powerdns-api-key-init" with kind Job: ... spec.template: Invalid value`, while
the Composition still reported `Synced=True` ([#179](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/179),
[core-provider#403](https://github.com/krateo-platformops/core-provider/issues/403)).

Every Job is now a `post-install,post-upgrade` hook with `before-hook-creation`. Each upgrade
deletes the old Job and runs the new one, so db-sync and the keystone registrations re-run on
upgrade as OpenStack-Helm intends. Teardown Jobs (db-drop, and the clean Jobs that delete Glance
images or storage secrets) are `pre-delete` hooks instead, so they run only on uninstall. On
0.3.40 and earlier they ran at install as plain Jobs. Measured with core-provider 2.13.72:
- hooks run on install and on upgrade, and the upgraded Job runs the new template;
- the controller does not wait for workloads to be Ready before running them, so a pod that
  waits on a hook Job through kubernetes-entrypoint cannot deadlock it;
- a release that failed on a plain Job recovers by itself: the next version's hook replaces the
  plain Job;
- a single 420-second hook, and three 120-second hooks in sequence, completed with no timeout.

Helm runs hooks one at a time in weight order and waits for each. A Job therefore takes its
weight from its role, in bands of dependency depth: db-init and the keystone registrations,
then db-sync and ks-endpoints, then storage-init, then bootstrap. `hack/validate-job-hooks.py`
proves, per chart, that each hook sorts after every Job it waits on, directly or through the
pods behind a service it waits on. It fails on any Job that is not a hook.

Every hook Job is bounded by `spec.activeDeadlineSeconds`, 1800 seconds by default
(`helm3_hook_deadline_seconds` overrides it per chart; a positive `jobs.<name>.activeDeadlineSeconds`
overrides it per Job). 1800s is about 2.7 times the slowest Job measured anywhere (672s, on the #179 upgrade); on a cold
install the slowest of 161 Jobs took 101s.

**core-provider's own limit comes first.** Current versions, 2.13.194 among them, stop each hook after 15 minutes (`cdc.helmTimeout`
in core-provider's chart) and then try the install again, with growing pauses and no limit on the number of attempts. From the third
failed attempt the component reports `Ready=False/InstallFailing`. So a hook that needs longer never succeeds: raise
`cdc.helmTimeout` above your slowest Job. Older versions, 2.13.72 among them, had no limit of their own: a hook that couldn't
start failed at the Job's deadline, with `DeadlineExceeded`, and the component still reported `Ready=True`
(core-provider#403). That happened to cinder on a cold 0.3.42 install, waiting on Ceph objects nothing creates (#204, #196).
`hack/validate-job-hooks.py` fails on any hook Job without a positive deadline.

Two costs, both measured:
- **Hooks re-run on every revision.** Krateo wrote two Helm revisions per upgrade, six seconds
  apart, so each hook ran twice. OpenStack-Helm Jobs are idempotent; the cost is time.
- **A controller restarted mid-operation re-runs every hook.** The release is left pending,
  and about five minutes later the next controller pod rolls it back and runs the operation
  again. That happens to plain Jobs too, but hooks make an operation longer.

On a cluster still on 0.3.40 or earlier, a hook Job of the same name replaces the plain Job on
the first upgrade. Nothing has to be deleted by hand.

Helm never deletes hook resources when it uninstalls a release, and a completed hook Job can't
delete itself (`hook-succeeded`), because kubernetes-entrypoint waits on dependency Jobs by name
for as long as the component is installed. So each chart also renders `<component>-hook-cleanup`,
a `pre-delete` hook that runs last at uninstall and deletes that release's install/upgrade hook
Jobs and their pods (#206). It runs in an image the chart's own Jobs already use, with a Role
limited to listing and deleting Jobs in the namespace. It always exits 0, so a failed cleanup
leaves the Jobs behind rather than blocking the uninstall. Jobs left by uninstalls before this
version stay: `kubectl -n <ns> delete jobs -l release_group=<release>` removes them.
`hack/validate-hook-cleanup.py` checks every chart that renders a hook Job, and runs the cleanup
against a stand-in API.

### Horizon sessions move to the database: every Horizon user is logged out once

Horizon now keeps sessions in its MariaDB (`session_engine: django.contrib.sessions.backends.db`)
instead of memcached. That is what lets the OIDC back-channel logout receiver find and end a
user's sessions (`conf.horizon.backchannel_logout`, off by default, see
[docs/configuration.md](docs/configuration.md)). Sessions created under the cache engine are not
carried over. **The upgrade that changes the engine logs every Horizon user out once.** They
sign in again, and nothing else is lost. The `django_session` table already exists: the
`horizon-db-sync` hook's `manage.py migrate` has always created it, because
`django.contrib.sessions` is in Horizon's `INSTALLED_APPS`. To keep the old behaviour, and
forgo back-channel logout, set
`componentValues.horizon.conf.horizon.local_settings.config.session_engine` back to
`django.contrib.sessions.backends.cache`.

### A component keeps the API version it was created at

The composition API version is derived from the chart version (`0.3.30` → `v0-3-30`), so a
bump changes it. That alone is harmless: Helm matches an object on name, namespace, kind and
group, so a move between served versions patches it in place and keeps its UID.

What breaks a component is being left out of the manifest. Helm prunes it, the object is
re-created with a new UID, and Krateo derives the Helm release name from the UID. The component
then has **two** releases: the one whose Deployments are actually running, and a new one that
can never succeed, because its Deployments would have to change `spec.selector` on objects that
already exist under the other release's name and Kubernetes forbids that. Measured on a real
upgrade: `mariadb-92wd4czz` at revisions 4, 5 and 6, all `FAILED`, beside `mariadb-9c847c79`
revision 2 `DEPLOYED` and serving the database. The cause was
[#166](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/166), and a
component that exists now stays in the manifest across a bump.

The orchestrator also **pins**, so that a component's reads and writes stay on one schema. A
component that already exists is emitted at the version it was *created* at, which Krateo records
write-once on the object as the annotation `krateo.io/composition-origin-version`:

```sh
kubectl -n openstack get mariadb mariadb \
  -o jsonpath='{.metadata.annotations.krateo\.io/composition-origin-version}'
# v0-3-28     <- created by 0.3.28, still emitted at v0-3-28 after later bumps
```

A component that does not exist yet is emitted at the current version. An existing component
with no stamp, or whose stamped version is no longer served, is emitted at the current version
if that is served, otherwise at the newest served one. Nothing is needed from you.

### The cost: a value you add later is silently dropped on a pinned component

A pinned component is read and written **through its origin version's schema**, and an older
schema is a narrower one. The apiserver **prunes** every field a schema does not declare — on
writes, and, counter-intuitively, on reads as well. Measured on Kubernetes 1.36, with one
object written through the newer endpoint and read back through both:

```text
GET /apis/composition.krateo.io/v0-3-30/.../mariadbs/mariadb   ->   spec: {a, b}
GET /apis/composition.krateo.io/v0-3-28/.../mariadbs/mariadb   ->   spec: {a}
```

Same object, same storage. `b` is still there; the older endpoint simply does not hand it over.

**On a PINNED component, any `spec.componentValues.<name>` property this blueprint adds after
the component's origin version therefore does nothing.** It is not rejected and it raises no
event: it is dropped on the way in, and the only symptom is a setting that has no effect. A
component is pinned only while its migration is not approved (next section); with the default
`upgradePolicy` it follows the migration and sees every value. If a value you set appears to be
ignored, read the component's `upgradePolicy` and the annotation above.

To give a pinned component a newer value, either approve its migration (next section), or
recreate it: delete its Composition and let the orchestrator emit it fresh, which re-stamps the
origin at the current version. Expect that component's workloads to be recreated.

### The pin and instance migration: one writer per component

The pin and core-provider's **instance migration** both decide which version a component's
object is written through, so only one of them may act for a component. Migration rewrites every
instance through the *new* endpoint and retires the old controller; a pin still writing the
object at its origin would undo that on every reconcile.

The umbrella reads each component's `CompositionDefinition` and pins only while its migration
is **not** approved, using the same predicate core-provider's engine evaluates:

| `spec.upgradePolicy` | Migration | The umbrella emits the component at |
| -------------------- | --------- | ----------------------------------- |
| `Automatic`, or unset (the default) | approved | the current version once served; until then, the newest served |
| `Manual` with `krateo.io/upgrade-to-version: <current served version, e.g. v0-3-48>` | approved | the same |
| `Manual` without that annotation, or naming any other version | not approved | its origin version (pinned) |
| `Paused` | not approved | its origin version (pinned) |

Up to 0.3.48 the umbrella pinned regardless of the policy. That was meant to be harmless under
`Automatic` because the old version used to be pruned, but core-provider now keeps a version
a release revision still uses, so on an upgraded install every component stayed at its creation
version: values a component gained since were dropped on store, and the old version was never
retired (#233). Measured on GKE, 0.3.47 → 0.3.48. From this fix, a component whose migration is
approved follows it.

```sh
# inspect
kubectl -n openstack get compositiondefinitions \
  -o custom-columns='NAME:.metadata.name,VER:.spec.chart.version,POLICY:.spec.upgradePolicy'

# keep a component on its origin version (opt it out of migration)
kubectl -n openstack patch compositiondefinition mariadb --type=merge \
  -p '{"spec":{"upgradePolicy":"Paused"}}'
```

Pausing migration has its own price, and it is the other side of the same coin: a paused
component's instances stay on their origin version forever, so the CRD keeps every version it
has ever served instead of retiring them. Decide it per component, not fleet-wide by reflex.

The mechanism is in
`blueprints/openstack/chart/templates/_helpers.tpl` (`osh.pinVersion`), asserted by
`hack/validate-origin-version-pin.py`, and tracked as
[krateo-platformops/core-provider#303](https://github.com/krateo-platformops/core-provider/issues/303).

### New values land one pass later, at the new version

On an upgrade, a component whose migration is approved gets its **new values only once its
`CompositionDefinition` serves the new version**: `status.apiVersion` is the new
`composition.krateo.io/<version>` and its `Ready` condition has status `True` (any reason,
`ScaledToZero` included; `ControllerActive` is not required). Until then the umbrella re-emits the
component **unchanged**: its live spec, at the version it was last written at (its
`krateo.io/composition-version` label, which core-provider stamps on every write). Neither the
spec nor the label moves, so the controller that owned it keeps it. If the label is missing or
names a version the CRD no longer serves, the umbrella re-emits at the version it resolved instead.

Before this, the render that moved a definition to the new chart also wrote the new values at the
OLD API version, because the new one was not served yet. The object kept its old
`krateo.io/composition-version` label, so the old controller ran the old chart with the new
values. Measured on GKE 2026-11-15 (0.3.64 → 0.3.65, core-provider 2.13.102; #228): 3 of 33
components did that, and the old chart's pre-upgrade Job rotated passwords early.

What you see, and what it costs:
- During an upgrade a component does not change on the first pass(es); its new values land in
  the pass after its definition reports the new version `Ready`.
- A `componentValues` change made while a definition is not `Ready` (including outside an
  upgrade, if its reconcile is failing) is applied once it is `Ready` again.
- While held, the umbrella re-emits the whole live spec, so its release records every field in
  it. A field added to a component Composition by hand (not through `componentValues`) is
  therefore removed by the next write of the new values, where before it would have been left
  alone. Set component values through `componentValues`.
- If a component's Composition is deleted at the instant its spec is read, there is no live spec
  to keep, and the umbrella emits the values it computed, as before.
- A component that does not exist yet, and a component whose migration is not approved (pinned,
  above), are emitted exactly as before.

The mechanism is `osh.holdValues` and `osh.holdVersion` in the same file, asserted by
`hack/validate-two-phase-values.py`.

```sh
kubectl -n openstack get compositiondefinitions \
  -o custom-columns='NAME:.metadata.name,API:.status.apiVersion,READY:.status.conditions[?(@.type=="Ready")].status'
```

### neutron finds its tunnel interface by itself

neutron's `network.interface.tunnel`, the host NIC that carries VXLAN tunnel traffic, defaults to empty. The OVS
agent's init then uses the interface of the default route, which works on any node. Set it only when tunnel traffic
must leave through another NIC.

**Existing installs keep `ens4`.** The field used to default to `ens4`, a GCE NIC name. That old schema default was
written into each stored neutron object (#179), and upgrading doesn't remove it.
- On GCE, `ens4` is the right NIC, so nothing changes.
- On any other node, the OVS agent's init stops with `Var LOCAL_IP is empty`. Clear the field, or set the node's NIC:

  ```yaml
  componentValues:
    neutron:
      network:
        interface:
          tunnel: ""        # or the NIC, e.g. eth0
  ```

### neutron's underlay MTU

neutron's VXLAN networks ride on the node NICs that carry the tunnel traffic, the underlay. Each VXLAN packet carries
50 bytes of overhead, so neutron gives a VXLAN network an MTU of the underlay's MTU minus 50, and tells its guests so
through DHCP. It learns the underlay's MTU from `network.underlayMTU`, default 1500, which reaches neutron as
`global_physnet_mtu` and ML2 `path_mtu`.

**Set it when your nodes' MTU is below 1500**, to that MTU:

```yaml
network:
  underlayMTU: 1460
```

- **Why:** on 1460-MTU nodes, with the default 1500, neutron advertised 1450 while only 1410 fit through the tunnel.
  Small packets and SSH worked, and full-size frames were dropped. dp303 run 4 measured this with a full-size
  don't-fragment ping (#433).
- **The refusal:** the OVS agent's init reads the tunnel NIC's MTU, the NIC it already finds from the route (above). It
  refuses to start when that MTU is below the value neutron uses for tunnels. Its message names the value to set. A NIC
  whose MTU cannot be read is refused too.
- **Examples, not requirements:** the GKE nodes dp303 ran on had NIC MTU 1460 (measured 2026-11-21), so `underlayMTU:
  1460` there. Check your VPC's MTU. Jumbo-frame underlays can raise it, up to 9216.
- **An explicit `componentValues.neutron` entry wins** (`conf.neutron.DEFAULT.global_physnet_mtu`,
  `conf.plugins.ml2_conf.ml2.path_mtu`). A standalone Neutron Composition sets those two directly. The refusal compares
  `path_mtu`, else `global_physnet_mtu`, else 1500.
- **Existing networks keep their MTU:** neutron fixes a network's MTU when it creates the network. After raising or lowering
  `underlayMTU`, change older VXLAN networks with `openstack network set --mtu <underlayMTU - 50> <network>`. Their guests
  pick the new value up when their DHCP lease renews.

`hack/validate-underlay-mtu.py` checks all of this and runs the refusal.

**Upgrading to the release that adds it:**
- **If your nodes' MTU is below 1500, set neutron's MTU through `componentValues` BEFORE you upgrade, on the release
  you are running.** `network.underlayMTU` cannot be set before the upgrade: releases before this one have no `network`
  field, so the API server drops it, the upgrade writes the default 1500, and the OVS agent refuses to start on the
  first node it reaches. That node's DHCP, L3, metadata and nova-compute agents then stay down until the value is set
  (measured on GKE, 1460-MTU nodes, upgrading 0.3.71: r074 run 2). Earlier releases do accept neutron's own settings
  under `componentValues.neutron`, and this release lets them win over `network.underlayMTU`, so set both to your nodes'
  MTU in the Openstack spec first:

  ```yaml
  componentValues:
    neutron:
      conf:
        neutron:
          DEFAULT:
            global_physnet_mtu: 1460
        plugins:
          ml2_conf:
            ml2:
              path_mtu: 1460
  ```

  Wait for neutron to be Ready on the release you are running (it restarts once for this setting), then upgrade: the
  OVS agent reads 1460 and starts. Afterwards you may move the value to `network.underlayMTU: 1460` and remove the
  `componentValues.neutron` entry; neutron receives the same spec either way, so that does not restart it.
  `hack/validate-underlay-mtu.py` part 5 checks this block: 0.3.71's schema keeps it and has no `network`; this release
  renders 1460 into neutron and its refusal check; and the spec is the same after the move.
- **neutron rolls once, on every install, even at 1500.** The first upgrade to this release adds `global_physnet_mtu`
  to `neutron.conf` and `path_mtu` to `ml2_conf.ini`; before it, neither line was rendered. Each neutron workload carries
  a hash of its configuration, so neutron-server, the RPC server and the OVS, L3, DHCP and metadata agents restart once.
- **A brief neutron API gap is expected.** neutron-server runs one replica by default, and its rollout allows one
  unavailable (#286), so the network API is briefly unavailable while it restarts. That is the rollout, not a fault.
  Later upgrades that leave `underlayMTU` unchanged do not roll neutron for it.

### External networks: provider networks and floating IPs (#307)

Without this, br-ex has no wire: neutron allocates floating IPs and they reach nothing. `external` wires an uplink NIC
to br-ex on the nodes that run the L3 agents, and has neutron-kog create the external (provider) networks. Unset, it
changes nothing. This is the first phase (P0, inputs and guards); L3 high availability and BGP are later phases.

**Set `external` when you install.** Adding it to a running install isn't tested and isn't supported (#517): the OVS agents
restart, and br-ex gets a wire while VMs are running.

**Network prerequisites.** An external network is a real layer-2 segment, so it needs one on the nodes:

- **A dedicated NIC, or a VLAN interface on a trunk,** on every node that runs an L3 agent (`openstack-network-node=enabled`),
  with **no IPv4 address and not the node's default route.** The OVS agent's init refuses to start on one that has
  either, because bridging it would move the address and cut the node off (below). The node's primary NIC is never the
  uplink.
- **The physical router's address** on that segment (`gateway`), and a range of addresses on it that nothing else uses
  (`allocationPools`), for the floating IPs and the routers' gateway addresses.
- **On a managed Kubernetes cluster there usually is no such layer-2 segment:** nodes are VMs on a routed virtual network
  with one NIC each. Such a cluster can run the install and the guests, but a floating IP needs a segment you build
  yourself for the test, for example an overlay between the nodes and a router outside the cluster. That recipe is a test
  environment, not part of this blueprint.

**The inputs:**

```yaml
spec:
  kogCredentials:
    enabled: true
  external:
    mtu: 1500                          # the external physnet's MTU (optional)
    uplinks:
      default: eth1                    # every node the OVS agent runs on...
      byLabel:                         # ...except nodes carrying a label...
        - key: openstack-network-node
          value: enabled
          interface: eth2
      byHost:                          # ...or named
        node-a: eth3
    networks:
      - name: public                   # the network's name in neutron
        physnet: external              # default; must map to br-ex
        type: flat                     # flat (default) or vlan
        cidr: 203.0.113.0/24
        gateway: 203.0.113.1           # the physical router; outside every pool
        allocationPools:
          - start: 203.0.113.100
            end: 203.0.113.200
      - name: vlan100
        type: vlan
        segmentationId: 100            # vlan only
        cidr: 198.51.100.0/24
        gateway: 198.51.100.1
        allocationPools:
          - start: 198.51.100.10
            end: 198.51.100.50
```

- **`uplinks`** become neutron's `auto_bridge_add` for br-ex. `default` applies to every node the OVS agent runs on,
  compute nodes included, and the init refuses a node that lacks the NIC. When only the network nodes have it, use
  `byLabel` on `openstack-network-node` and no `default`. Each `byLabel` and `byHost` entry becomes one helm-toolkit
  DaemonSet override, so the OVS agent runs as one DaemonSet per entry, each with its own `neutron-etc` Secret. A node that
  several entries select takes `byHost`, then `byLabel` (the last entry highest), then `default`. Changing an uplink
  restarts the OVS agents it reaches.
- **`mtu`** becomes ML2 `physical_network_mtus: external:<mtu>`.
- **`networks`** become neutron-kog CRs, one `NeutronNetwork` and one `NeutronSubnet` each, both named `external-<name>`:
  `router:external: true`, the provider type, physnet and segment, and on the subnet the gateway, the pools and DHCP off.
  A `vlan` network also adds `vlan` to the ML2 type drivers and its physnet to `network_vlan_ranges` (with no range: provider
  VLANs only, no tenant allocation). A subnet appears one reconcile after its network, once neutron-kog has reported the
  network's id; the umbrella is not Ready until it does (`openstack-external-networks-pending`).
- **`segmentationId` must not be edited after creation** on a VLAN or tunnel network: before oasgen-provider 1.1.0,
  neutron-kog sends it on every update and neutron refuses it (oasgen-provider#960). Delete the network and declare it again to change it. Flat networks are not
  affected. Provider type, physnet and segment are create-only in neutron, so editing them on an existing CR changes nothing.

**The order of an install.** One `Openstack` spec holding `kogCredentials.enabled` and `external.networks` works. Install it first:
it creates the `openstack-kog-clouds` Secret that neutron-kog needs. Then install neutron-kog 0.2.0 or later in the release's
namespace with `authBridge.cloudsSecret: openstack-kog-clouds` and `authBridge.osInterface: internal`. Until its CRDs are served the networks are deferred, not
refused: nothing of neutron-kog's is rendered, everything else installs, and the umbrella reports `Ready=False` (Creating) with
the reason "waiting for neutron-kog's CRDs", listing the networks in the ConfigMap `openstack-external-networks-pending`. The
networks appear on the first reconcile after the CRDs exist, and their subnets one reconcile after that.

**What the neutron-kog operator needs.** neutron-kog 0.2.0 or later, installed in the release's namespace, with
`authBridge.cloudsSecret: openstack-kog-clouds` and `authBridge.osInterface: internal` (README "Driving this OpenStack with Krateo KOG operators"). Provider
attributes are admin-only, so the networks are created with the admin clouds.yaml `kogCredentials.enabled` renders. The CRs'
`NeutronNetworkConfiguration` and `NeutronSubnetConfiguration` (`openstack-external-networks`) point at a Secret holding a
placeholder token, which the operator's auth proxy replaces. On a cluster, the render is refused while the neutron-kog CRDs
lack the provider fields (absent CRDs only defer, above), because an older operator would drop `provider:*` and `router:external` on the
way in and neutron would create an ordinary tenant network.

**The render is refused, naming the field,** for:

| input | refusal |
|---|---|
| `networks` without `neutron` selected | nothing would create them |
| `networks` without `kogCredentials.enabled` | the operator has no admin credentials |
| `networks` without any `uplinks` | no node has a NIC on br-ex |
| two networks with one `name` | names are unique |
| a `physnet` that does not map to br-ex | unknown physnet (neutron's `bridge_mappings`, default `external:br-ex`) |
| `type: vlan` without `segmentationId` | a VLAN network needs its id |
| `type: flat` with `segmentationId` | a flat network has no segment |
| a `cidr` that is not IPv4, or a `gateway` outside it | |
| a pool with start after end, or outside the `cidr` | |
| a `gateway` inside a pool | neutron would hand the router's address out as a floating IP |
| two overlapping pools | |

**The OVS agent's init refuses to start** (upstream divergence `neutron-307`) when a configured uplink:

- **does not exist** on the node (upstream skips it without a word);
- **carries the node's default route;**
- **holds any IPv4 address** (upstream moves the address to the bridge but not its routes).

Each message names the interface and `external.uplinks`. The check covers every `auto_bridge_add` entry, including ones
you set through `componentValues.neutron`.

**Network nodes.** neutron's L3, DHCP and metadata agents and its netns cleanup now schedule on
`openstack-network-node=enabled` and no longer on `openstack-control-plane` (the label table above). **Every
`openstack-network-node` node must also carry `openvswitch=enabled`:** the agents wait for an OVS agent Ready on their own
node. **Upgrading from a release that scheduled them on `openstack-control-plane`:** label the nodes that should run the
agents before upgrading, `kubectl label --overwrite node <node> openstack-network-node=enabled openvswitch=enabled`. Until a
node carries the label, the new agents have nowhere to run. While the orchestrator can read the nodes and none carries the label,
it refuses to render the upgrade: the Composition reports `Ready=False`, naming the label, and retries until you label the nodes.
The revision already deployed stays as it is, so the old agents keep running on their current nodes meanwhile (measured
on an upgrade from 0.3.75: "Upgrading to 0.3.76" below).

**Removing a network from `external.networks`** removes its two CRs within two reconciles, and neutron-kog then asks neutron
to delete the network. neutron answers 409 while ports or floating IPs still use it, and the CRs stay in deletion until the
delete succeeds. Delete the floating IPs and routers first. Take the networks out of the list before you set
`kogCredentials.enabled: false` or leave out neutron: after that nothing can delete them, and they stay as they are.

**Removing the whole order deletes no network.** The CRs stay, and so does the database. Order again with the same
`external.networks` and the networks, their ids, their floating addresses and the routers' addresses are the same as before. A
network that the new order no longer lists is deleted, as above. Three things to know:

- **The CRs are what recognises a network, by its id.** A network that somebody else made with the same name is never taken
  over. Delete the CRs, or remove neutron-kog's CRDs, and the next order can't find its networks: neutron refuses to create
  a second one on the same physnet or VLAN (409), and the order doesn't become Ready.
- **Deleting a kept CR by hand** (`kubectl delete`) leaves the network in neutron, also while an order is running. To delete a
  network, take it out of `external.networks`.
- **If you delete the database's volumes,** leave the CRs or delete them: the next order makes the networks again, with new ids.

**Not verified on a cluster yet:** the reconcile of these CRs by neutron-kog (its provider fields and the update body are
read from its source and checked offline), the controller's RBAC to create and read the CRs, and a floating IP's traffic.
`hack/validate-external-network.py` checks every rendered object and runs the init refusals against stand-ins for `ip` and
`ovs-vsctl`.

### When a network node or its agents stop

**Routers don't move by themselves.** A router runs on one network node. While that node is down, its floating addresses and
the outgoing traffic of its networks stop. With only the L3 agent stopped and the node alive, the router keeps working as it is:
changes don't reach it, and machines behind it get no metadata until the agent is back. So start the agent again first.

**To move a router by hand**, as an administrator:

1. Find the agents: `openstack network agent list --router <router>` shows where it is,
   `openstack network agent list --agent-type l3` shows which agents are alive.
2. Make sure the old node no longer answers for the router. It is switched off, or you run
   `ip netns delete qrouter-<router id>` on it. Otherwise two nodes answer for the same addresses.
3. `openstack network agent remove router --l3 <old agent> <router>`
4. `openstack network agent add router --l3 <new agent> <router>`

**To have routers moved automatically**, order:

```yaml
componentValues:
  neutron:
    conf:
      neutron:
        DEFAULT:
          allow_automatic_l3agent_failover: true
```

`neutron-periodic-worker` then moves every router whose L3 agent has not reported for 150 seconds to a live one. It cannot tell a
dead node from a stopped agent. **If only the agent is down**, for example during a slow image pull or a RabbitMQ fault, the router
still runs on the old node and answers there too, until that agent is back and cleans up. Connections can break in that time.
Routers aren't moved back.

**DHCP moves by itself** (`allow_automatic_dhcp_failover`, on by default, as in Neutron). A network whose DHCP agent has not
reported for 150 seconds gets another one, so new machines still get an address. This is safe with the old node alive: both answer
with the address that Neutron recorded for the machine.

Moving a router by hand and the automatic move were measured on a cluster. For the DHCP agent, this was seen too: when the stopped agent
comes back, the old namespace of a moved network can stay on its node. `ip netns delete qdhcp-<network id>` removes it there.

### Running guests on KVM

By default (`compute.virtType: qemu`) nova runs guests in QEMU software emulation. That works on any node, slowly.
To run them on KVM:

**What you need:** compute nodes that expose `/dev/kvm` to their pods, labelled `openstack-compute-node=enabled` and
`openvswitch=enabled`. Then set:

```yaml
compute:
  virtType: kvm
```

- **What kvm sets:**
  - nova gets `[libvirt] virt_type = kvm` and `cpu_mode = host-model`;
  - libvirt gets `virt_type = "kvm"`.
- **The refusal:** libvirt's DaemonSet gains an init container, `libvirt-kvm-check`, that refuses to start on a node
  without `/dev/kvm`. Its message says what to enable, with no provider assumed. The check runs in libvirt, because
  libvirtd's qemu processes are what open `/dev/kvm` when a guest starts. Without the device every boot would otherwise
  fail later, inside nova, far from the cause.
- **qemu changes nothing:** every chart renders as it always has. `hack/validate-virt-type.py` checks all of this and
  runs the refusal script.

**How compute pods land there.** nova-compute, libvirt, ceilometer-compute and cyborg-agent schedule only on nodes
labelled `openstack-compute-node=enabled`, and neutron's OVS agent and openvswitch on `openvswitch=enabled`. The
umbrella's `nodeLabelPreconditions` and `hack/validate-node-label-preconditions.py` own this. So:
- give those labels to the KVM nodes only;
- leave `openstack-compute-node` off the other nodes;
- if you taint the KVM nodes, add the matching toleration to the umbrella's `tolerations`, which reaches every pod.

**Getting `/dev/kvm`: examples.** These are examples, not requirements. Any node that exposes `/dev/kvm` works. Check
your provider's documentation for the instance types and images that support it.
- **Bare metal:** enable VT-x (Intel) or AMD-V (AMD) in the firmware and load the `kvm_intel` or `kvm_amd` module.
- **GKE** (measured 2026-11-17): create a node pool with `--enable-nested-virtualization`. N2 Ubuntu nodes in such a pool
  show `vmx` in `/proc/cpuinfo`, `/dev/kvm` and a working `KVM_CREATE_VM`; a pool without the flag shows none of these.

  ```sh
  gcloud container node-pools create compute-kvm --cluster <cluster> --region <region> \
    --machine-type n2-standard-8 --image-type UBUNTU_CONTAINERD --enable-nested-virtualization \
    --node-labels=openstack-compute-node=enabled,openvswitch=enabled
  ```
- **AWS** (not measured here): `.metal` instance types expose the host's virtualization directly.
- **Azure** (not measured here): VM sizes that support nested virtualization, such as the Dv3/Ev3 families and later.

### Driving this OpenStack with Krateo KOG operators

The KOG operators (keystone-, neutron-, glance-, nova- and cinder-kog) need credentials. Never copy the admin password by hand
(#228). Opt in, and keystone renders them from the install's own generated admin root:

```yaml
kogCredentials:
  enabled: true
```

Everything lands in the Openstack release's namespace. Install the KOGs there too: the auth proxies mount
`openstack-kog-clouds`, and a Pod can mount only a Secret in its own namespace. Other namespaces aren't supported yet,
and the schema refuses `kogCredentials.namespace`.

| Object | Consumed by | What it is |
|---|---|---|
| Secret `openstack-kog-clouds` (key `clouds.yaml`) | the auth proxies of keystone-, neutron-, glance- and cinder-kog | rendered by an ExternalSecret from the identity-admin root. Cloud `openstack`: keystone's internal endpoint, the admin user and project, interface `internal`, the region. |
| Secret `openstack-kog-token` (key `token`) | nova-kog (apiKey auth, no proxy) | an admin token. Keystone tokens here last 12 hours (`token.expiration: 43200`), so a CronJob, `keystone-kog-token`, re-mints it every 6 hours. A post-install,post-upgrade hook Job mints it when keystone installs or upgrades. |
| ConfigMap `openstack-kog-endpoints` (no secret) | you, when you install nova-kog | `nova_url`: nova's internal endpoint from keystone's catalog, with the admin project id from the token response appended (`.../v2.1/<project id>`). `keystone_url`: keystone's internal endpoint. `region_name`. keystone's runs write `keystone_url` and `region_name`; nova's own hook writes `nova_url` when nova installs or upgrades. |

Set each KOG to these names (read from each KOG chart's default branch, 2026-11-17; the cinder-kog row from its tag 0.1.0, 2026-12-06):

| KOG | Setting | Its default | Set it to |
|---|---|---|---|
| keystone-kog | `authBridge.cloudsSecret` | `keystone-clouds` | `openstack-kog-clouds`. Or skip the clouds file: `authBridge.openrcSecret: keystone-keystone-admin` (0.4.1 and later). |
| neutron-kog | `authBridge.cloudsSecret` | `neutron-clouds` | `openstack-kog-clouds` |
| glance-kog | `authBridge.cloudsSecret` | `glance-clouds` | `openstack-kog-clouds` |
| cinder-kog | `authBridge.cloudsSecret` | `cinder-clouds` | `openstack-kog-clouds` |
| all four proxies | `authBridge.osInterface` | `internal` | `internal`, set explicitly: the KOGs run in the same cluster as this OpenStack, so they use its internal endpoints. neutron-kog and keystone-kog are dropping this default, and an install that leaves it unset will then be refused ([openstack-neutron-operator-kog#52](https://github.com/krateo-blueprints/openstack-neutron-operator-kog/issues/52)). |
| all four proxies | `authBridge.osCloud` | `openstack` | leave the default. The key `clouds.yaml` is fixed: the proxy mounts the Secret at `/etc/openstack` and reads that file. |
| nova-kog | `nova.url` (chart value, required) | empty | the `nova_url` of `openstack-kog-endpoints`: `kubectl -n openstack get configmap openstack-kog-endpoints -o jsonpath='{.data.nova_url}'` |
| nova-kog | `spec.authentication.apiKey.tokenRef` on each `<Kind>Configuration` | sample: `nova-token` / `krateo-system` / `token` | name `openstack-kog-token`, namespace the Openstack release's, key `token` |

How the token and the endpoints are written:
- **A failed mint fails keystone's release, on purpose.** Each run tries at most 4 times, because keystone locks a user
  after 5 failures. When the hook Job gives up, keystone's install or upgrade fails, and so does every KOG that would
  have used a stale token. Fix the cause, then re-run the hook with `rerunHooks.keystone` (below).
- **nova writes `nova_url` itself.** Keystone installs before nova, when keystone's catalog has no compute entry yet.
  nova's chart runs a post-install,post-upgrade hook Job, `nova-kog-endpoints`. It waits for `nova-ks-endpoints` and
  nova's API, then writes `nova_url`. It runs the same program as keystone's Job, so both resolve the same URL, and
  it fails nova's release after 4 tries, as keystone's does. Once nova is in the catalog, keystone's runs write the
  same `nova_url` too.
- Only the mint step holds the admin password. keystone's writer may patch `openstack-kog-token` and
  `openstack-kog-endpoints`; nova's may patch `openstack-kog-endpoints` only. nova's step reads nova's own admin openrc
  (`nova-keystone-admin`, which nova's other keystone Jobs already read).
- Each writer sends a JSON merge patch of only its own keys: nova's names `nova_url` alone, and keystone's names
  `nova_url` only once it resolved one. So neither clears what the other wrote.
- Both objects are read back from the live cluster on every render, so a reconcile never resets them.
- `hack/validate-kog-credentials.py` checks the clouds file, the jobs and the writers' permissions. It runs the mint
  program against a stand-in keystone, and runs both writers against each other in both orders, against a stand-in
  Kubernetes API. It also checks that nothing else in the blueprint reads these objects.
- **glance-kog, and neutron-kog before 0.6.0, read `clouds.yaml` only when their proxy starts.** After the admin password
  rotates, restart them: `kubectl -n openstack rollout restart deployment <their auth-bridge deployment>`. Until then they
  log in with the old password, and keystone locks the account after five failures. keystone-kog and neutron-kog from 0.6.0
  re-read their Secret.

**The KOG set for 0.3.85.** This is the set release 0.3.85 was tested with, the same as for 0.3.84:

| Component | Version | Chart (OCI) |
|---|---|---|
| oasgen-provider | 1.18.0 | `oci://ghcr.io/krateo-platformops/charts/oasgen-provider` |
| keystone-kog | 0.6.0 | `oci://ghcr.io/krateo-blueprints/charts/openstack-keystone-operator-kog` |
| neutron-kog | 0.6.1 | `oci://ghcr.io/krateo-blueprints/charts/openstack-neutron-operator-kog` |
| glance-kog | 0.2.0 | `oci://ghcr.io/krateo-blueprints/charts/openstack-glance-operator-kog` |
| nova-kog | 0.1.17 | `oci://ghcr.io/krateo-blueprints/charts/openstack-nova-operator-kog` |
| Cinder KOG | 0.2.1 | `oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog` |

Evidence, 2026-12-26, in the run described above ("What 0.3.85 has actually been run through"): a project, network, router,
server, volume, volume attachment and floating IP were created and deleted through these KOGs. Tags of a Keystone project and
of a Glance image were set, and restored after someone removed, added or changed one in OpenStack. One known fault: a
`ComputeQuota` resource of nova-kog 0.1.17 does not finish deleting (krateo-blueprints/openstack-nova-provider-kog#452).

Upgrading an installation that sets its own API groups: take the Cinder KOG from 0.1.x to 0.2.1 or later, not to 0.2.0, and
neutron-kog from before 0.6.0 to 0.6.1 or later, not to 0.6.0. With 0.2.0 and 0.6.0 the upgrade can stop at
`ResourceGroup is immutable`.

0.3.83 was tested with oasgen-provider 1.18.0, keystone-kog 0.5.1, neutron-kog 0.6.0, glance-kog 0.1.3, nova-kog 0.1.16 and
Cinder KOG 0.2.0. Releases 0.3.76 to 0.3.82 were tested with oasgen-provider 1.0.0, keystone-kog 0.4.3, neutron-kog 0.2.1, glance-kog 0.1.3,
nova-kog 0.1.13 and Cinder KOG 0.1.0 (evidence: krateo-blueprints/krateo-openstack-blueprint#515).

The nova-kog repo is now `krateo-blueprints/openstack-nova-provider-kog`. The rename did not change its chart, which
is still `openstack-nova-operator-kog`.

**oasgen-provider: use the one your cluster has.** It exists once per cluster, and Krateo's installer brings its own. A
second installation fights with the first over the same CRD, and an older one removes fields from it without a message.
So look first. This installs 1.18.0 from OCI, chart and CRDs in step, only where there is none. Run it before the KOGs:

```bash
if ! have=$(kubectl get deployment -A -l app.kubernetes.io/name=oasgen-provider \
    -o jsonpath='{.items[*].metadata.labels.app\.kubernetes\.io/version}'); then
  echo "could not read the cluster: nothing installed"
elif [ -n "$have" ]; then
  echo "oasgen-provider $have is already here: nothing installed"
else
  for c in oasgen-provider-crds oasgen-provider; do
    helm upgrade --install "$c" "oci://ghcr.io/krateo-platformops/charts/$c" --version 1.18.0 \
      -n krateo-system --create-namespace --wait || break
  done
fi
```

If one is already here, its version must be 1.0.0 or later and not retracted (list below). If it isn't, update it where it
came from: on a cluster made by Krateo's installer, that is the installer. This blueprint's own tests use 1.18.0.

Never use 1.0.1: oasgen-provider has retracted it (it stops sending a nested field that the update schema omits, and
says nothing). Some KOG READMEs show an unpinned install from `charts.krateo.io`, which serves 0.10.0; don't use it.
Before you choose any other version, check oasgen-provider's own
[retracted-versions.yaml](https://github.com/krateo-platformops/oasgen-provider/blob/main/retracted-versions.yaml). On
2026-12-24 it lists 0.53.0, 0.54.0, 0.66.0, 0.69.0, 0.70.0, 0.77.0, 0.83.0, 0.85.0, 0.85.1, 0.91.0, 1.0.1 and 1.8.0.

**The Cinder KOG** (repo
[krateo-blueprints/openstack-cinder-provider-kog](https://github.com/krateo-blueprints/openstack-cinder-provider-kog),
chart `openstack-cinder-provider-kog`) turns Cinder volumes (block storage v3) into the Kubernetes kind `Volume`
(`blockstorage.openstack.krateo.io/v3-0`; create, get and delete, no update). It was built for #308, where Cinder stores
volumes in Ceph. Like keystone-, neutron- and glance-kog it ships a Keystone auth-bridge proxy, so it consumes the same
Secret, `openstack-kog-clouds` (key `clouds.yaml`), and no other credential. Install it in the Openstack release's
namespace, as the others:

```bash
helm upgrade --install openstack-cinder-provider-kog \
  oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog --version 0.2.0 \
  -n openstack --set authBridge.cloudsSecret=openstack-kog-clouds \
  --set authBridge.osInterface=internal
```

Its catalog service type is `block-storage`, which keystoneauth matches to the `volumev3` entry the blueprint registers.
From 0.2.0 it also has the kind `VolumeMetadataItem`: one metadata key of a volume per object, other keys are left alone.
Its own README, at tag 0.2.0, asks for oasgen-provider 0.80.0 or later, except the retracted versions.

**Evidence for oasgen-provider 0.80.0, used by earlier releases:**
- 2026-11-17, nova-kog's owner: all 6 nova Kinds of that time had their RestDefinitions Ready and Synced on 0.80.0. This
  was a local kind cluster against an unreachable endpoint, so nothing was created. It is recorded in nova-kog's
  [docs/configuration.md](https://github.com/krateo-blueprints/openstack-nova-provider-kog/blob/main/docs/configuration.md),
  in the oasgen-provider version table.
- 2026-11-21, this repo's data-plane test, on GKE with blueprint 0.3.74-main.gc16973f: the four KOGs' 14 RestDefinitions
  were Ready, and a nova `Instance` was created, went `ACTIVE` on KVM and was deleted, against a real Nova.
- 2026-11-21, nova-kog's owner: 0.80.0 grants the controllers read access to their API-key Secret.

0.80.0 lacks the fix for a 401 during create (oasgen-provider PR #793, "a 401 means nothing was created, so retry",
merged 2026-11-17 and first released in 0.82.0); without it, a create refused with 401 can strand the resource.
oasgen-provider 1.0.0 (tagged 2026-11-28) contains that fix: its tag is a descendant of the merge commit
`e6bb7cec6843031cbb5850083fc0048b9f625a42` (read with the GitHub compare API, 2026-12-06). So on 1.0.0 the caveat no
longer applies. On 0.80.0, mint the KOG credentials shortly before creating resources.

### High availability

High availability for the stateful core is opt-in and arrives phase by phase (#309). Today:

```yaml
ha:
  enabled: true
```

- **memcached:** 3 replicas behind a headless Service, as the StatefulSet `memcached-ha`. Every component that builds
  a memcache server list names each replica, so every client hashes a key to the same replica. Without `ha`, memcached
  is one ClusterIP with ClientIP affinity: each client sticks to one replica, so several replicas would hold
  disagreeing caches (keystone's token-validation and revocation caches among them). That is why more than one
  memcached replica without `ha` is refused. Switching `ha` on starts the cache empty; nothing else is lost.
- **The node refusal:** with `ha`, the render is refused while fewer than 3 nodes carry
  `openstack-control-plane=enabled`. The replicas use required anti-affinity, one per node, so on fewer nodes the rest
  would stay Pending. The check runs on every render (core-provider 2.13.0 or later); `<release>-node-label-preconditions` says what it
  wants.
- **Off changes nothing:** every chart renders as it always has.

**RabbitMQ's host count has one source,** with or without `ha`: `componentValues.rabbitmq.pod.replicas.server`. Every
component that lists RabbitMQ hosts gets the list, so its transport URL (and ceilometer's notification URLs) lists every
node. A component whose `componentValues` set a different count or broker is refused. watcher names the headless
Service, whose DNS answers every ready node. Use 1 or 3: RabbitMQ 4.x keeps its users and queues by majority, so two
nodes stop when either is lost.

**RabbitMQ is 4.3 in both messaging backends (#618),** and every client runs quorum queues
(`haTopology.messagingQuorumConf`): 4.x has no mirrored queues and 4.3 refuses the transient queues oslo.messaging
declares by default. The broker is StatefulSet and Service `openstack-rabbitmq`, with a 10Gi volume per node.

RabbitMQ and MariaDB move to their operators in later phases (#309). `hack/validate-ha-propagation.py` checks all of
the above against the rendered charts.

**RabbitMQ on its operator (`messaging.backend: operator`, #309 H2b), for fresh installs:**

```yaml
messaging:
  backend: operator
```

- **The broker:** a RabbitmqCluster `openstack-mq`, run by the RabbitMQ cluster-operator, which
  [krateo-blueprints/rabbitmq-operator-blueprint](https://github.com/krateo-blueprints/rabbitmq-operator-blueprint)
  installs. That blueprint needs cert-manager.
- **No release yet:** neither that blueprint nor this mode has a release until the H2 live tests have run.
- **Image:** pinned to `rabbitmq:4.3.9-management`, never the operator's default.
- **Administrator:** comes from the install's generated root.
- **Clients:** every component lists the cluster's pods and runs quorum queues, which RabbitMQ 4.x needs.
- **Users and vhosts:** instead of a rabbit-init Job, each component's RabbitMQ user, vhost, permissions and policies
  are messaging-topology-operator resources, fed by the same generated root. The vhosts are retained on deletion, and
  the policies drop the `ha-*` keys 4.x refuses. Every pod that waited on the Job waits on those resources being
  Ready.
- **Each user's password Secret is the umbrella's, and comes first.** The topology operator refuses a User whose Secret
  does not exist yet, and ESO writes a Secret seconds to a minute after its ExternalSecret (measured 3-85 s on GKE,
  H2 run 4). So the umbrella writes `<component>-rabbitmq-topology-user` (username and password from the component's
  root, labelled `rabbitmq.com/topology-operator: "true"`), and creates the component only once that Secret exists,
  labelled; until then the component is listed in `openstack-install-pending`. Its chart imports the name and renders no
  projection of its own. Run 4, before this, measured every messaging component's first install refused 1-2 times and
  retried for up to 198 s.
- **A component installed on its own, without the umbrella,** is passed no name: its chart writes the projection
  itself in the same release, and its first User create is refused until ESO has written the Secret, then admitted on
  core-provider's next retry.
- **Refusals, on the Composition's status:** the rabbitmq component refuses a cluster without the operator's CRD,
  and an install that already runs the chart-mode broker; moving one over is a separate migration (H2c).
- **`chart`, the default:** the same RabbitMQ version, the same quorum queues; users and vhosts come from the rabbit-init Jobs.
- **Gate:** `hack/validate-messaging-operator.py` checks all of the above, for both backends.

**nova-compute's liveness checks the process only (#146).** Upstream's liveness and startup probes ping nova-compute
over RPC, so a RabbitMQ outage restarted every hypervisor's agent at once and repaired nothing. Readiness keeps the RPC
check, so the outage still shows as NotReady. `hack/validate-nova-compute-liveness.py` runs the rendered probe.

### A component reads Ready=False/HooksMayNotHaveRun

core-provider (#563, fixed in 2.13.108 by #569) can leave a component's first install `deployed` with its post-install
hooks never created. That happens when every composition-dynamic-controller loses its lease mid-install, for instance
while GKE resizes the control plane (measured 2026-11-17: cyborg's pods sat in `Init` forever). A core-provider that
carries the fix marks such a release `krateo.io/hooks-unverified`, and the component reads
`Ready=False/HooksMayNotHaveRun`. Removing that annotation by hand only stops the report. It does not run the hooks.

**From core-provider 2.13.128** an interrupted FIRST install (a release that never had a deployed revision) is uninstalled
without hooks and installed again, hooks included, at most 3 times; then the component reads `HooksMayNotHaveRun` as
before (core-provider#629). The annotation `krateo.io/interrupted-install-recovery: manual`, on the CompositionDefinition
or the composition, keeps the manual path.
- **Measured at 0.3.74 on GKE (2026-11-23):** tacker's and cyborg's controllers were force-deleted during their first
  install. Each was reinstalled once and became Ready with every hook Job Complete. Their databases were kept. Tacker's
  volume claims were deleted and created again: they belong to a release that had never been deployed.
- **An interrupted upgrade is not reinstalled.** A once-deployed tacker killed mid-upgrade was rolled back and upgraded
  again, with its claims and data kept. Its Helm history keeps the interrupted revision as `pending-upgrade` beside the
  newer `deployed` one (2.13.128): to tell whether an operation is in progress, read the latest revision only.
- **The recovery below, at 0.3.74:** step a was used to start that upgrade, and step c on cyborg (Ready about 3 minutes
  after the delete). Both components were healthy, so neither cleared a real `hooks-unverified` annotation.

Recover in this order:

**a) Re-run the hooks with `rerunHooks.<component>`.** Set it on the Openstack resource to the current time:

```yaml
rerunHooks:
  cyborg: "2026-11-18T10:00:00Z"
```

- The umbrella passes the token to that component alone, as its `krateo.rerunHooksToken`. Every component schema
  declares it, and no template renders it.
- The component's values change, so core-provider runs a real helm upgrade. Every hook runs again: each install hook
  is also an upgrade hook, which `hack/validate-rerun-hooks.py` enforces.
- core-provider then clears the annotation itself. No other component moves.
- To run them again later, set a new time.

A label or annotation on the Composition would do nothing, because core-provider upgrades only on a change of chart
version, of the spec's values, or after healing drift. A spec key the CRD doesn't declare does nothing either: it's pruned.

**b) Or run the hooks by hand.** Render the component's chart at the deployed version and values, apply its hook Jobs
(`helm template ... --show-only` the hook templates), and wait for each to complete. Check what they set up (users,
databases, endpoints), then remove the `krateo.io/hooks-unverified` annotation.

**c) Last resort: delete the component's Composition.** The umbrella re-creates it, and a fresh install runs every hook
(measured on GKE: Ready 4 minutes after the delete). It is destructive: it uninstalls everything the first install
created, so only do this for a component whose state you can lose.

### Start ordering follows what each program calls (0.3.72)

Measured on a fresh 0.3.71 install on GKE:
- ceilometer-notification started before nova's vhost existed, and its workers died with `NOT_ALLOWED` until it did
  (#298).
- manila's bootstrap failed 7 times until nova-api was up (#299).

From 0.3.72:
- **ceilometer-notification waits for the vhosts it consumes.** It waits for the rabbit-init Job of every vhost it
  consumes (`conf.notification_vhost_jobs`, passed by the umbrella from the same list as `conf.notification_vhosts`).
  The cost: on a fresh install it starts only after nova, neutron and heat have run their rabbit-init Jobs, so it is
  the last of them to come up.
- **Every Job that calls an OpenStack API waits for that API.** Its kubernetes-entrypoint waits for each service its
  script's `openstack` commands call (`hack/validate-job-service-dependencies.py`, from an explicit map of CLI noun to
  service type).
- **manila's bootstrap now waits for keystone, glance, nova and manila-api.** So the umbrella creates manila after
  glance and nova. glance's storage-init and octavia's bootstrap now wait for keystone.

### Upgrading from 0.3.78 or earlier: approve the compute tier, and give the console its address

Two settings to check **before** an upgrade from 0.3.78 or earlier to 0.3.80 or later, besides the NodePort below (0.3.84):

- **The compute-tier approval.** In 0.3.79 and later releases only a holder of `approve-compute-tier` may set
  `openstack.krateo.io/compute-approved` (see "The compute tier needs an approval"), and `profile: full` asks for it on every
  update of the object. In 0.3.87 and later the same applies to `full-strict` and to component lists that include Nova. An
  `Openstack` object without it, for example one created where `openstack-capabilities` was not installed, has its next
  change refused. Have an approver (a cluster administrator holds the right) set it first:

  ```sh
  kubectl -n <namespace> annotate openstack <name> openstack.krateo.io/compute-approved=yes
  ```

- **The console and deep-link addresses.** The descriptor (`<name>-blueprint-descriptor`) replaces the `*.example.com`
  placeholders with the installation's own addresses: `console.url` when it is set, otherwise `https://horizon.<baseDomain>`
  when `publicEndpoints` is on and Horizon is selected; the logout address is `<console.horizonUrl>/auth/backchannel-logout/` when `console.horizonUrl` is set,
  otherwise the latter, and either only while Horizon's sign-out receiver is on. A host under `example.com` counts as not set. From the release after 0.3.89,
  without both no descriptor is published, and one published by an earlier release is removed. With `console.url` and no
  public endpoints, set `console.horizonUrl` as well (or `blueprintContract.sso.logout.backchannelLogoutUrl`). Note that `console.url` is what the
  platform's link opens, so a console address there opens the console, not a project.

### Upgrading to 0.3.84: Horizon is no longer on NodePort 31000

Up to 0.3.83 Horizon's Service took NodePort 31000 of every node by default. From 0.3.84 it is `ClusterIP`, so that way in is gone
after the upgrade. If you use it, set this on the `Openstack` resource **before** you upgrade:

```yaml
spec:
  componentValues:
    horizon:
      network:
        dashboard:
          service:
            type: NodePort
```

A `type` you have already set stays. Without the NodePort, `kubectl -n openstack port-forward svc/horizon-int 8080:80` opens Horizon
at `http://localhost:8080`.

### Upgrading to 0.3.75: APIs run two replicas, and every pod requests resources

This upgrade adds pods and starts reserving capacity (#286, #283). See "Cluster size" above for the totals. Check
that the cluster has room before you apply it:
- **MariaDB and RabbitMQ restart once** as well. From 0.3.75 their pods hash only what decides a credential's data, so a later
  release that changes other fields of a credential manifest no longer restarts them (#449).
- **Every pod is replaced once**, because its resources change. Each API rolls with the new strategy straight away:
  its second replica, and then each replacement, starts before an old pod is deleted.
- **A pod that does not fit stays Pending.** Before, every pod requested nothing, so a full cluster still accepted
  more. If a surge pod cannot be scheduled, the rollout waits, and the old pod keeps serving.
- **A stored replica default can hold a component at 1 replica.** If your `componentValues.<component>.pod.replicas`
  set some keys, the API server stored the schema's old default, 1, for that component's other replica keys when it
  created the Composition. They stay at 1 after the upgrade. Set them explicitly.
- **With `publicEndpoints` off, the public and admin catalog URLs become the internal ones (#451, #326).** The endpoint
  hooks rewrite them in place. Up to 0.3.74 they pointed at `http://<service>.openstack.svc.cluster.local`, port 80, which
  nothing serves. An address you set yourself (`endpoints.<type>.host_fqdn_override.public`, or `hosts.public` as an IP or a
  map) is kept.
- **The charts' own Ingress objects and ingress Services are off by default** in glance, horizon, ironic, keystone, neutron,
  nova, placement and swift, as they already were in the others (#451). Their Services selected `app: ingress-api`, and no
  ingress controller is part of this blueprint. If you run one that uses them, set the component's `manifests.ingress_*` and
  `manifests.service_ingress_*` back to true, and set `host_fqdn_override.public` so the catalog names it.
- **An explicit `spec.enabled` that lists trove or octavia now selects nova and glance too** (and, for trove, neutron), with
  what they need, such as libvirt and placement. Both services call them, and keep one Keystone session from their first
  call on (#462). A `profile` install already had them.

## Configure

For anything between the profiles, set **`spec.enabled`** to an explicit component list — it
overrides `profile` and is expanded to its **transitive dependency closure** (a list that includes Nova needs the
[compute-tier approval](#the-compute-tier-needs-an-approval)):

```yaml
apiVersion: composition.krateo.io/v0-3-8   # derived from the chart version (0.3.8 -> v0-3-8)
kind: Openstack
metadata:
  name: openstack
  namespace: openstack
spec:
  enabled:
    - heat            # -> heat + keystone + rabbitmq + mariadb + memcached
```

Per-component overrides go under `spec.componentValues.<name>`, and each one is deep-merged into
that component's chart values. Every component exposes **every top-level key of its chart's
`values.yaml`**: `conf`, `pod`, `manifests`, `endpoints`, `network`, `images`, and also `labels`
(node selectors, which decide placement), `bootstrap`, `extraObjects`, `jobs`, `secrets` and the
rest. The fields declared under them are typed (`images.pull_policy`, replica counts,
`manifests.*` switches as booleans, `labels.*.node_selector_{key,value}` as strings,
`extraObjects` as a list of manifests, `neutron.network.interface.tunnel`, Horizon
`network.dashboard.service.type`); any other key below them passes through **untyped**
(`x-kubernetes-preserve-unknown-fields`), so for example
`componentValues.keystone.conf.keystone.DEFAULT.debug: true`,
`componentValues.nova.pod.useHostNetwork.novncproxy: true` or
`componentValues.nova.labels.api_metadata.node_selector_value: enabled` reaches the chart. The
typing happens in each component's own Composition CRD: the umbrella keys `componentValues` by
component name and passes each entry through untouched, because embedding the component schemas
there would multiply the umbrella CRD's size by every version it still serves. Up to 0.3.44 every
component was narrower than this (nova exposed only `images`), and an override outside the
declared fields was pruned by the Composition CRD with only a client-side warning (#209). On a
component created before that, a newly exposed key can still be dropped: see "Any
`spec.componentValues.<name>` property this blueprint adds after a component's origin version"
below. The
orchestrator also carries a `blueprintContract` v2 stanza (the v1 `serviceContract` key was retired in 0.3.76; a Composition created earlier
still stores it, and the render ignores it). Usage and health are emitted by
[krateo-platformops/cmp-usage-collector](https://github.com/krateo-platformops/cmp-usage-collector), not by this chart (its emitter was removed in 0.3.68).
Events and alerts of the OpenStack services are not provided: nothing records them as `Event` objects on the instance.
The whole surface is documented in [docs/configuration.md](docs/configuration.md), and the
CRD/schema in [docs/api.md](docs/api.md).

### Upgrading to 0.3.76: label the network nodes first

neutron's L3, DHCP and metadata agents and its netns cleanup move from `openstack-control-plane` to
`openstack-network-node` (#307). **Before you apply 0.3.76 over 0.3.75 or earlier,** label the nodes that should run
them -- usually the ones that run them now -- with both labels:

```
kubectl label --overwrite node <node> openstack-network-node=enabled openvswitch=enabled
```

Every node that carries `openstack-network-node=enabled` must also carry `openvswitch=enabled` (see the labelling block
above). Their node image must ship the `openvswitch` kernel module, as Ubuntu's does (on GKE: `UBUNTU_CONTAINERD`).

**If you upgrade without the label, the running cloud is not touched.** The umbrella refuses to render 0.3.76: its
Composition reports `Ready=False` with `ChartRenderable=False`, naming the label and the command. The components keep
running the previous release, and the render proceeds by itself on the next reconcile after you label the nodes.

Measured on GKE with core-provider 2.13.177 (2026-12-16), upgrading the `plain` set of 31 components from 0.3.75 with a
server running. The upgrade was applied without the label and was refused, while the 0.3.75 components stayed
Ready. The three nodes that ran the agents were then labelled. The render proceeded 7 seconds later, and all 31
components and the umbrella were Ready on 0.3.76 9 minutes after that. The server kept running on the same Nova id
throughout.

### Monitoring

`spec.monitoring` adds the **openstack-monitoring** component (#312), which sends the install's metrics and alerts to
the Krateo observability stack. It is explicit opt-in: only `enabled: true` turns it on. Unset (the default) is off,
exactly like `false`.

**Recommended when alert-provider is installed** (the Krateo installer's portal feature ships it):

```yaml
spec:
  monitoring:
    enabled: true
    otlpEndpoint: http://otel-collector-daemonset-local.krateo-system.svc:4318   # the default; any OTLP/HTTP endpoint
```

With `enabled: true` on a cluster that does not serve alert-provider's `Alert` and `Metric` CRDs, the umbrella refuses
to render and says why on its status, naming alert-provider. Its CRs would otherwise fail to apply.

- **What it scrapes.** One OpenTelemetry collector Deployment scrapes three sources and forwards them as OTLP to
  `otlpEndpoint`:
  - **openstack-exporter 2.0.0-alpha** reports per-service API availability (`openstack_<service>_up`) and nova and neutron
    agent liveness. It logs in as its own Keystone user, `openstack-exporter`, whose password is a generated root,
    `openstack-credential-identity-user-openstack-exporter`. Nova, Neutron and Placement show their services and
    agents only to an admin, so this user has the admin role on the `service` project, like every service user.
  - **A standalone mysqld-exporter v0.21.0** logs in to the `mariadb` Service as MariaDB's `exporter` user (the
    `openstack-credential-oslo-db-exporter` root). The mariadb chart's sidecar exporter is not used: its 2019 image
    gates the database pod's readiness, and switching it on restarts the only database replica.
    - The mariadb chart creates the user for any host (`krateo.exporterUser`, set by this value).
    - The grants are PROCESS, BINLOG MONITOR and SLAVE MONITOR, with at most 3 connections. It does not get `SELECT ON *.*`,
      so it cannot read the OpenStack databases.
    - Turning it on adds a Job to mariadb and does not change its StatefulSet.
  - **RabbitMQ's `/metrics/detailed`** gives per-queue depth and consumers on every server pod. The `rabbitmq_prometheus` plugin
    serving it is already enabled. It is scraped only when rabbitmq is selected.
- **Why a plain Deployment.** The collector is a Deployment, not an `OpenTelemetryCollector` CR: the Krateo
  observability stack runs no OpenTelemetry Operator (checked in krateo-platformops/installer on 2026-11-18). Its own
  collectors are deployed from the upstream opentelemetry-collector Helm chart. If the installer adds the operator, the
  collector should become a CR.
- **Cloud-agnostic.** Nothing in the defaults is cloud-specific. The endpoint is an input, and the credentials come from
  the install's generated roots through ESO.
- **The alerts.** These are alert-provider `Alert` CRs in the release namespace, the only namespace the install writes
  to. alert-provider reconciles Alerts in every namespace. They are defined in one file,
  `blueprints/openstack-monitoring/chart/files/alerts.yaml`:
  - an API down for Keystone, Glance, Nova, Neutron, Cinder or Placement;
  - a Nova service or Neutron agent down;
  - MariaDB unreachable;
  - a RabbitMQ queue that is not drained.
  - Only the alerts for selected components are rendered: an absent service's metric reads 0 and would fire forever.
  - Each alert links a runbook in [docs/runbooks/](docs/runbooks/openstack-api-down.md).
  - Every scrape job has a companion alert, `openstack-scrape-down-<job>`. HyperDX reads a window with no data as 0,
    so without the companion a dead scrape would silence the alerts that fire on high values.
  - These are metric alerts, so a firing notifies and shows on the portal's alerts page. It opens no Incident:
    alert-provider opens Incidents only for counted log records, and only in its home namespace. Putting them in
    `krateo-system` would gain nothing.
- **Off, nothing changes.** Unset or `false`, the render is byte-identical to a release without this value: no
  component, no definition, no credential root. `enabled: [openstack-monitoring]` is refused, because this value is the
  one switch.
- **Not measured yet, as of 2026-11-18.** No cluster has run this component. Phase 2 measures the rest:
  - the metric names, which are cited against each exporter's source at the pinned tag rather than scraped;
  - the default endpoint drops traffic from a node with no Krateo node agent (a tainted node, for instance);
  - how HyperDX evaluates the gauges and the grouping.

  `hack/validate-openstack-monitoring.py` is the gate.
- **Never delete** `openstack-credential-identity-user-openstack-exporter`. Like every root, it holds the only copy of
  the password, and it is kept when monitoring is switched off.

## Examples

- [examples/identity-profile/](examples/identity-profile/README.md) — one `Openstack`
  Composition (`profile: identity`) rolling out the identity plane, with verify steps.
- [examples/openstack.yaml](examples/openstack.yaml) — a single orchestrator Composition
  (set `spec.profile` or `spec.enabled`).
- [examples/01-identity.yaml](examples/01-identity.yaml) — the identity plane per component.
- [examples/02-compute.yaml](examples/02-compute.yaml) — the compute plane per component plus
  the extended catalog.

Index: [docs/examples.md](docs/examples.md).

## Docs

- [docs/index.md](docs/index.md) — the doc bundle map.
- [docs/overview.md](docs/overview.md) — the design, the orchestrator readiness gate, the
  three planes, the service contract.
- [docs/usage.md](docs/usage.md) — install paths and access.
- [docs/configuration.md](docs/configuration.md) — the whole `Openstack` value surface.
- [docs/api.md](docs/api.md) — the `CompositionDefinition` CRD + the composition Kinds +
  `blueprintContract` v2 schema.
- [docs/examples.md](docs/examples.md) — the runnable manifests.
- [docs/release.md](docs/release.md) — how a tag publishes every chart to GHCR.
- [docs/log.md](docs/log.md) — curated history.
- [docs/quickstart.md](docs/quickstart.md) — deploy the umbrella + install the kagent SME.
- [docs/kolla-ansible-audit-and-helm-plan.md](docs/kolla-ansible-audit-and-helm-plan.md) —
  the upstream audit grounding the distribution-layer design.
- [docs/medium-openstack-as-a-service.md](docs/medium-openstack-as-a-service.md) — the
  narrative write-up.
- [docs/images.md](docs/images.md) — every container image a chart can run (generated).
- [docs/supply-chain.md](docs/supply-chain.md) — image inventory, CVE scan, and the pinning decision.
- [docs/llms.txt](docs/llms.txt) — the version-pinned LLM doc index.

The dashboard (Horizon) logs in as `admin` with the install's generated password (domain `Default`): `kubectl -n openstack get secret openstack-credential-identity-admin -o jsonpath='{.data.password}' | base64 -d`:

| Login | Identity → Projects (admin) |
| ----- | --------------------------- |
| ![Horizon login](docs/horizon-login.png) | ![Horizon dashboard](docs/horizon-dashboard.png) |

## Develop & release

`.github/workflows/release-tag.yaml` packages every `blueprints/*/chart` and pushes each to
GHCR on a semver tag (`git tag 0.1.0 && git push origin 0.1.0` →
`oci://ghcr.io/krateo-blueprints/charts/<component>:0.1.0`).

`.github/workflows/lint.yaml` runs on every PR: the `hack/validate-*.py` gates, one file each in
`hack/gates.d` (each states the defect it was written for), the umbrella `componentValues` schema-in-sync check
(`hack/gen-componentvalues-schema.py`), the service-contract SSO deep-link resolution, the
removed-values refusal, and the shared `lint-docs` documentation-standard job. A change adds a
`docs/log.d` file and, for a new gate, a `hack/gates.d` file. A pull request never touches
`docs/log.md`, which a bot renders on main after each merge, and never adds a check step to
`lint.yaml` by hand. See [docs/release.md](docs/release.md).

## License

Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

Everything under `blueprints/<component>/chart/` except the `openstack` umbrella is vendored
from [openstack-helm](https://opendev.org/openstack/openstack-helm) and
[openstack-helm-infra](https://opendev.org/openstack/openstack-helm-infra), which are
Apache-2.0. 815 files under `blueprints/*/chart/templates/` carry their own Apache-2.0 header
and copyright line, and those headers are authoritative for those files — the `NOTICE` names
the upstream copyright holders it can but is explicitly not exhaustive. Keep the headers when
rebasing onto a newer upstream.

The umbrella chart, the CompositionDefinitions, the gates under `hack/` and `tools/`, and this
documentation are original work of this repository, under the same license.
