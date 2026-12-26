---
type: Usage
title: krateo-openstack-blueprint — usage
description: How to install — one orchestrator Composition (profile or explicit component set) or the per-component blueprints directly — plus accessing OpenStack from inside the cluster and the Horizon dashboard.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack
tags: [openstack, install, orchestrator, horizon, keystone]
timestamp: 2026-08-11T00:00:00Z
---

# Usage

Two ways to install: the recommended **one orchestrator Composition**, or the
**per-component blueprints** driven directly. Both need a Krateo control plane
(`krateoSupportedVersion: ">= 2.5.1"`) already installed.

## Recommended: one orchestrator Composition

Register the orchestrator blueprint, then apply one `Openstack` Composition — it registers
the component `CompositionDefinition`s itself and emits each component `Composition` in order
as its dependencies become Ready.

Run the install steps in [README.md, Install](../README.md#install) instead of a copy of them
here: they apply the release-stamped CompositionDefinition and Composition for one `BP_VERSION`, and
wait until the API server serves the kind at that version before applying the Composition.
The in-repo `blueprints/*/compositiondefinition.yaml` and `examples/*.yaml` are templates
(`version: CHART_VERSION`, `apiVersion: composition.krateo.io/COMPOSITION_API_VERSION`) that
the release stamps; applied as they are, they do not install anything.

`profile: identity` brings up MariaDB + Memcached + Keystone + Glance + Horizon;
`profile: full` brings up the whole catalog (needs a large amd64 cluster — see
[quickstart](./quickstart.md) and `quickstart-compute.md`). The profiles `full` and `full-strict`, and component lists
that include Nova, need the [compute-tier approval](../README.md#the-compute-tier-needs-an-approval).

For anything in between, set **`spec.enabled`** to an explicit component list. It overrides
`profile` and is expanded to its **transitive dependency closure**, so you deploy exactly
what you ask for plus what it needs and nothing else:

```yaml
apiVersion: composition.krateo.io/v0-3-8   # derived from the chart version
kind: Openstack
metadata:
  name: openstack
  namespace: openstack
spec:
  enabled:
    - heat            # -> heat + keystone + rabbitmq + mariadb + memcached
```

Per-component overrides go under `spec.componentValues.<name>`; the umbrella passes them through
and each component's own CRD types them against its chart schema. See [configuration](./configuration.md) for the whole surface.

**Recommended when alert-provider is installed** (the Krateo installer's portal feature ships it): turn on monitoring,
which is off unless you ask (#312). It adds the openstack-monitoring component (an OpenTelemetry collector and two
exporters) and alert-provider Alert CRs in the install's namespace, each linking a runbook:

```yaml
spec:
  monitoring:
    enabled: true
```

Without alert-provider's CRDs the umbrella refuses `enabled: true` and names alert-provider on its status. See
[configuration](./configuration.md) and the README's "Monitoring" section.

## Or drive the per-component blueprints directly

Register the component `CompositionDefinition`s you want, then apply one Composition per
component — they self-order via OpenStack-Helm's `kubernetes-entrypoint` dep-checks.

The steps are in [README.md, Or drive the per-component blueprints directly](../README.md#or-drive-the-per-component-blueprints-directly),
for the same reason as above: one copy, with release-stamped files for one `BP_VERSION` and a wait
for each kind the example uses.

Each Composition's `spec` is the curated chart values (e.g. `images.pull_policy`, replica
counts, `neutron.network.interface.tunnel`, `nova.conf.nova.libvirt.virt_type`). Empty
`spec: {}` uses the validated defaults.

## One namespace per installation

All the Compositions of one OpenStack installation live in a single namespace (the examples
use `openstack`). Cross-component references resolve by fixed in-cluster Service DNS name, so
every component must share the namespace. The `CompositionDefinition`s themselves live in
`openstack-system`.

## The dashboard (Horizon)

Horizon logs in as `admin` with the install's generated password (domain `Default`): `kubectl -n openstack get secret openstack-credential-identity-admin -o jsonpath='{.data.password}' | base64 -d`; the Identity panels are
populated by Keystone. By default Horizon is reachable from inside the cluster only;
`kubectl -n openstack port-forward svc/horizon-int 8080:80` opens it on `http://localhost:8080`. Set
`componentValues.horizon.network.dashboard.service.type` to `LoadBalancer` for an external IP wherever the cluster implements LoadBalancer Services (a cloud provider's load balancer, or MetalLB on bare metal;
see [configuration](./configuration.md)).

### The console link

`status.url` on the Openstack resource is the address of the console, and `status.urlLabel` the text of the button that opens it. Set it
with `spec.console.url` (a full `https` URL; `spec.console.label` changes the text). Left empty, it is `https://horizon.<baseDomain>`
when `publicEndpoints` is enabled with a `baseDomain` and Horizon is deployed, and absent otherwise. Set `spec.console.projectId` to open it
in a project: `https://horizon.<baseDomain>/auth/switch/<projectId>/`.
See [configuration](./configuration.md).

## Accessing OpenStack (CLI)

From inside the cluster use the **internal** Keystone interface (`keystone-api:5000`):

```sh
# The admin openrc is the keystone-keystone-admin Secret, generated per install (#228); envFrom
# reads it without writing the password into the Pod object.
kubectl -n openstack run osclient --rm -it --restart=Never \
  --image=quay.io/airshipit/openstack-client:2025.1-ubuntu_jammy \
  --overrides='{"spec":{"containers":[{"name":"osclient","image":"quay.io/airshipit/openstack-client:2025.1-ubuntu_jammy","stdin":true,"tty":true,"command":["openstack","token","issue"],"envFrom":[{"secretRef":{"name":"keystone-keystone-admin"}}]}]}}'
```

`openstack endpoint list`, `service list`, `user list`, `catalog list` all succeed once the
identity plane is Ready.

## Quickstarts

- [quickstart](./quickstart.md) — the happy path: deploy the umbrella `Openstack`
  Composition, reconfigure a component via `spec.componentValues`, then optionally install
  the `openstack-blueprint-expert` kagent SME.
- `quickstart-kind.md` (repo root) — identity plane on a local kind cluster.
- `quickstart-compute.md` (repo root) — any cluster that can run the compute plane
  (Nova/QEMU, Neutron/OVS).
