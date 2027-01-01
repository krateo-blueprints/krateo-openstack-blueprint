---
type: Configuration
title: krateo-openstack-blueprint — configuration
description: The whole Openstack orchestrator value surface — profile, enabled, installDefinitions, ociRepo, componentValues (typed by each component's CRD), and the blueprintContract stanza.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack
tags: [openstack, configuration, values, service-contract]
timestamp: 2026-08-11T00:00:00Z
---

# Configuration

Everything below is the `spec` of an `Openstack` Composition (Kind `Openstack`,
`composition.krateo.io/v<chart-version-with-dashes>`), fully typed by the orchestrator chart's
`blueprints/openstack/chart/values.schema.json`. The per-component blueprints have their
own, smaller schemas; the orchestrator's `componentValues` mirrors them.

## Orchestrator top-level

| Field | Type | Default | Purpose |
| --- | --- | --- | --- |
| `profile` | string (`identity` \| `full` \| `full-strict`) | `identity` | `identity` = MariaDB+Memcached+Keystone+Glance+Horizon; `full` = every component (compute needs an amd64 cluster with the OVS kernel module); `full-strict` = `full` minus each component whose `components[].requires` the install does not provide (cinder, ironic, octavia, swift by default; cinder joins when `storage.backend` is not `none`). |
| `storage.backend` | string (`none` \| `ceph-rook` \| `ceph-external`) | `none` | The block-storage backend (#196, #308), passed to cinder as its `krateo.storageBackend` (a `componentValues.cinder.krateo.storageBackend` is refused). With `none`, `full-strict` leaves cinder out and a cinder selected anyway refuses to render, naming this value. With `ceph-rook` or `ceph-external`, cinder, libvirt and (with `storage.ceph.glanceStore: rbd`) glance consume Ceph through copies of the keys Ceph mints, never client.admin (README, "Storage: consuming a Ceph cluster"). |
| `storage.ceph` | object | see values.yaml | How the install consumes Ceph (#308). `sourceNamespace`: where the key Secrets live (empty: the release namespace). `clients.{cinder,glance}`: the Ceph users. `rook`: Rook's Secret conventions (ceph-rook). `keys.{cinder,glance,monHost}`: the operator-named Secrets (ceph-external, required). `pools.{volumes,images}`. `libvirtSecretUUID`. `glanceStore`: `pvc` or `rbd`. The pools, users and UUID reach every chart from here; `componentValues` may not set them. |
| `enabled` | array of string \| null | `[]` | Deploy exactly these components plus their transitive dependencies, **overriding** `profile`. E.g. `["heat"]` also brings up keystone, rabbitmq, mariadb and memcached. Empty uses `profile`. |
| `installDefinitions` | boolean | `true` | Register each component blueprint's `CompositionDefinition` as the first step. |
| `ociRepo` | string | `oci://ghcr.io/krateo-blueprints/charts` | Registry path holding the per-component blueprint charts. They are pulled at the orchestrator's own chart version. Up to 0.3.37 a `chartVersion` value chose it, and its schema default was frozen into every Composition at create time, so upgrades left the components behind (#179). A stale `chartVersion` in an existing Composition is accepted and ignored. |
| `tolerations` | array of toleration \| null | `null` | Kubernetes tolerations applied to **every pod** of every component: Deployments, StatefulSets, DaemonSets, Jobs and CronJobs, helm-toolkit's Jobs included. Each component receives them as OpenStack-Helm's `pod.tolerations.<component>` `{enabled: true, tolerations: <list>}`; an explicit `componentValues` entry wins. Needed on tainted nodes (see below). |
| `scheduling.controlPlaneNodeLabel` | object (`key`, `value`) | `openstack-control-plane` = `enabled` | The node label every control-plane pod selects on, and the node-label check wants. For clusters whose node labels you cannot change; see below. Compute, openvswitch and network-node labels are unaffected. |
| `console.url`, `console.label`, `console.projectId`, `console.requiresAcr` | string, string, string, string | `""`, `Open the console`, `""`, `""` | The address of this installation's console, published on the instance as `status.url`, and the text of the button that opens it, `status.urlLabel`. `url` is empty or a full `https` URL (no spaces, no braces, no `user:password@`). See below. |
| `console.horizonUrl` | string | `""` | Horizon's public address, `https://<host>` without a port or a path (a slash at the end is fine). Gives the published descriptor its logout address, `<horizonUrl>/auth/backchannel-logout/`, while Horizon's sign-out receiver (`componentValues.horizon.conf.horizon.backchannel_logout.enabled`) is on. Only the platform may set it. See "`blueprintContract`" below. |
| `accessEndLimitSeconds` | integer (1 or more) | not set | How long access can last after a sign-in is ended, at most. Set, an order whose times add up to more is refused (see below). |
| `componentValues` | object \| null | `null` | Per-component Composition `spec` overrides (see below). |
| `compute.virtType` | string (`qemu` \| `kvm`) | `qemu` | `kvm` sets nova `[libvirt] virt_type=kvm` and `cpu_mode=host-model` and libvirt's `virt_type`, and libvirt refuses to start on a node without `/dev/kvm` (hardware virtualization: VT-x/AMD-V on bare metal, nested virtualization on cloud VMs). `qemu` changes nothing. README "Running guests on KVM" (#303). |
| `network.underlayMTU` | integer (1280-9216) | `1500` | The MTU of the node NICs that carry neutron's VXLAN tunnels. neutron gets it as `global_physnet_mtu` and ML2 `path_mtu`, so a VXLAN network advertises `underlayMTU - 50`. The OVS agent's init refuses to start on a node whose tunnel NIC's MTU is below it, naming the value to set. Set it to your nodes' MTU when that is below 1500. An explicit `componentValues.neutron` entry wins. README "neutron's underlay MTU" (#433). |
| `external.uplinks` | object \| null | `null` | The NIC each node's br-ex is wired to (neutron's `auto_bridge_add`): `default` for every node the OVS agent runs on, `byLabel` (a list of `key`, `value`, `interface`) and `byHost` (node name to interface) for the nodes they select, each through one helm-toolkit DaemonSet override, so the OVS agent runs as one DaemonSet per entry. An uplink carries no IPv4 address and not the default route, and the OVS agent's init refuses to start on one that does, or that does not exist. README "External networks" (#307). |
| `external.mtu` | integer (576-9216) \| null | `null` | The external physnet's MTU, as ML2 `physical_network_mtus external:<mtu>`. |
| `external.networks` | array \| null | `null` | External (provider) networks, each created with its subnet by neutron-kog (0.2.0 or later, in the release's namespace) from a `NeutronNetwork` and a `NeutronSubnet` CR this release renders: `name`, `physnet` (default `external`), `type` (`flat` or `vlan`), `segmentationId` (vlan only), `cidr`, `gateway` (outside every pool), `allocationPools`. Needs `external.uplinks` and `kogCredentials.enabled`. The render is refused, naming the field, for a duplicate name, an unknown physnet, a vlan without a segment or a flat with one, a gateway outside the cidr or inside a pool, a pool outside the cidr or overlapping another. A vlan network's `segmentationId` must not be edited after creation (oasgen-provider#960). Removing a network deletes its CRs, and neutron-kog asks neutron to delete the network. README "External networks" (#307). |
| `kogCredentials.enabled` | boolean | `false` | Opt-in: keystone renders, in the release's namespace, `openstack-kog-clouds` (a clouds.yaml for the keystone-, neutron- and glance-kog auth proxies), `openstack-kog-token` (an admin token for nova-kog, re-minted every 6 h) and `openstack-kog-endpoints` (nova's and keystone's internal URLs and the region, no secret), all from the generated admin root; nova's own hook writes `nova_url` once nova registered its endpoint. A failed mint fails keystone's (or nova's) release. Cross-namespace isn't supported: `kogCredentials` takes no `namespace`. README "Driving this OpenStack with Krateo KOG operators" (#303). |
| `ha.enabled` | boolean | `false` | Opt-in high availability (#309). memcached runs 3 replicas behind a headless Service (`memcached-ha`), every component lists each replica in its memcache server list, and the render is refused while fewer than 3 nodes carry `openstack-control-plane=enabled` (when the orchestrator can read nodes). More than one memcached replica without it is refused. Off changes nothing. RabbitMQ's host count follows `componentValues.rabbitmq.pod.replicas.server` regardless. README "High availability". |
| `messaging.backend` | string (`chart` \| `operator`) | `chart` | `operator` runs RabbitMQ as a RabbitmqCluster `openstack-mq` (krateo-blueprints/rabbitmq-operator-blueprint, which needs cert-manager), for fresh installs only: every client lists its pods and runs quorum queues, and the rabbitmq component refuses a cluster without the operator's CRD or with a chart-mode broker already running. `chart` changes nothing. README "High availability" (#309). |
| `rerunHooks` | object \| null | `null` | A token per component name (non-empty string; an unknown name is rejected). Setting or changing `rerunHooks.<component>` passes it to that component alone, as its `krateo.rerunHooksToken`, which every component schema declares and no template renders. Its values change, so core-provider runs a helm upgrade and every hook runs again. Use the current time. The recovery for `Ready=False/HooksMayNotHaveRun` (README, #297). |
| `monitoring` | object | `enabled` unset (off) | The openstack-monitoring component (#312), explicit opt-in. `enabled`: only `true` turns it on, and is refused where alert-provider's `observability.krateo.io/v1alpha1` Alert and Metric CRDs are not served; unset and `false` are off. `otlpEndpoint`: where its collector sends OTLP (default the Krateo node agent's node-local Service). Off, the render is byte-identical; listing `openstack-monitoring` in `enabled` is refused. See below. |
| `publicEndpoints` | object | `enabled: false` | The APIs, Horizon and the noVNC console over HTTPS from outside the cluster, through one Gateway API Gateway with an HTTPRoute per public endpoint of a selected component, a cert-manager Certificate and an ingress NetworkPolicy (see below, #311). Off changes nothing. |
| `blueprintContract` | object | chart default | Blueprint integration descriptor, contract v2 (see below). |
| `contractEmitter` | object | absent | Removed in 0.3.68 (see below). |

## `publicEndpoints` — the APIs and Horizon over HTTPS (#311)

Needs a Gateway API implementation and cert-manager (Krateo: `features.ingress`); on a live cluster the render is
refused while their CRDs are absent. The README's "Public endpoints" section has the example and the live checks.

| Field | Type | Default | Purpose |
| --- | --- | --- | --- |
| `enabled` | boolean | `false` | Render the Gateway, the routes, the Certificate and the NetworkPolicy, and move each selected component's public endpoint to its hostname. |
| `baseDomain` | string | `""` | Every public hostname is `<service>.<baseDomain>`, e.g. `keystone.cloud.example.com`. Required when enabled. |
| `ironicWithoutSignIn` | boolean | `false` | Ironic has addresses that work without signing in, because servers use them while they start. With `ironic` selected, `publicEndpoints` is refused unless this is `true`. Only the platform may set it. |
| `gatewayClassName` | string | `agentgateway` | The GatewayClass of the Gateway API implementation. |
| `gateway.name` | string | `openstack-gateway` | The Gateway; its certificate Secret is `<name>-tls`, each route `<name>-<service>`. |
| `gateway.addresses` | array of string \| null | `null` | Reserved IP addresses for the Gateway. |
| `tls.issuerRef.{group,kind,name}` | strings | `cert-manager.io`, `ClusterIssuer`, `""` | The cert-manager issuer of the Gateway's certificate. `name` is required when enabled. |
| `hsts.maxAge` | integer | `31536000` | `Strict-Transport-Security` max-age on every HTTPS response (no `includeSubDomains`, no `preload`). |
| `networkPolicy.enabled` | boolean | `true` | Deny ingress to the install namespace by default; allow the namespace itself, `nodeCIDRs`, the Gateway's proxy pods (to the routed ports), the internet to the proxy pods only, and `allowNamespaces`. A pod labelled `krateo.io/networkpolicy-exempt` is selected by no policy (opt-out). |
| `networkPolicy.nodeCIDRs` | array of string \| null | `null` | The CIDRs of the nodes' own addresses. Required with the policy on: the host-network data-plane pods reach RabbitMQ and the APIs from them. Include each node's own address in the pod range, if it has one, as a `/32` (README, "nodeCIDRs"). |
| `networkPolicy.allowNamespaces` | array of string \| null | `null` | Namespaces whose pods may reach the install namespace, e.g. the OpenStack KOG operators'. |
| `proxyNamespace` | string | `""` | Where the implementation runs the Gateway's proxy pods (label `gateway.networking.k8s.io/gateway-name`). Empty: the install namespace. |

What each component receives is the table `publicEndpointRoutes` (endpoint, hostname, backend Service) and
`publicEndpointComponents` (Ingress switches turned off, `proxyHeaders`, endpoints referenced from other charts,
Horizon's settings) in the orchestrator's `values.yaml`, merged under `componentValues`, so an explicit
`componentValues` entry wins. `hack/validate-public-endpoints.py` checks both tables against the charts.

## `tolerations` — tainted nodes

A trusted-tenant vcluster (krateo-acmp) copies its node pool's taint, `krateo.io/trusted-tenant=<namespace>:NoSchedule`,
onto every child node. A pod without a matching toleration schedules nowhere: every DaemonSet desires 0 pods and every
Deployment, Job and CronJob sits Pending. One list on the Openstack resource reaches every pod:

```yaml
spec:
  tolerations:
    - key: krateo.io/trusted-tenant
      operator: Equal
      value: my-namespace
      effect: NoSchedule
```

`hack/validate-tolerations.py` renders every chart, at defaults and with every workload manifest on, and fails if a pod
template carries anything but that list. Without `tolerations` nothing changes: every chart renders as before.

## `scheduling.controlPlaneNodeLabel` — clusters whose node labels you cannot change

Every component chart pins its control-plane pods (APIs, databases, queues, schedulers, hook Jobs, CronJobs and test pods) to
the node label `openstack-control-plane=enabled`, and the orchestrator refuses to render while no node carries it. Where the
nodes are generated and carry only the standard labels (`kubernetes.io/os`, `kubernetes.io/arch`, `kubernetes.io/hostname`),
that label can never be put on them and `profile: identity` cannot install. Name a label they already carry:

```yaml
spec:
  scheduling:
    controlPlaneNodeLabel:
      key: kubernetes.io/os
      value: linux
```

`key` and `value` are set together and must be a Kubernetes label key and a non-empty label value; the schema refuses anything else.
Any string works as the value, `yes`, `on`, `true`, `null` and `010` included: every template quotes the selector it renders, so none is
read as a boolean or a number (`hack/validate-node-selector-strings.py`). The same holds for a `componentValues.<component>.labels.<role>.node_selector_value`.

- **What moves.** Every `labels.<role>` of every component whose chart default is `openstack-control-plane=enabled`: 142 roles in
  35 components (`libvirt` and `openvswitch` have none). The list is generated from the charts
  (`blueprints/openstack/chart/files/control-plane-roles.yaml`, `hack/gen-control-plane-roles.py`), not kept by hand.
- **What does not.** The compute (`openstack-compute-node`), `openvswitch` and network-node (`openstack-network-node`) labels are
  unchanged, and still needed by the components that use them (README, node labels).
- **The check follows.** The node-label precondition, its refusal message and the `<release>-node-label-preconditions` ConfigMap read
  the same value, so the nodes the check wants and the nodes the pods select cannot differ. With `ha.enabled`, the three-node count
  is of this label too.
- **`componentValues` wins.** The setting is merged under `componentValues`, so
  `componentValues.<component>.labels.<role>.node_selector_key` (or `_value`) overrides the setting for that role. A component
  every one of whose control-plane roles is set that way is no longer checked against the setting (the label you set there is
  not checked, as before); one with a role left on the setting still is.
- **Default.** The default is the charts' own label and changes nothing: every component's spec renders as before.

`hack/validate-control-plane-label.py` renders every pod of the identity components (hooks and tests included) and every chart
both ways, and checks the precondition against nodes that carry only standard labels.

## `console` — the console's address on the instance

The Openstack resource publishes where to open this installation's console as `status.url`, with `status.urlLabel` as the text of
the button; a portal that reads them shows the button. The address is, in order:

1. `console.url`, when set (empty, or a full `https` URL without spaces, braces or `user:password@`);
2. otherwise, with `publicEndpoints.enabled` and a `baseDomain`, and Horizon among the managed components,
   `https://horizon.<baseDomain>`, the hostname `publicEndpoints` gives the dashboard;
3. otherwise none: both fields are cleared (set to null), so a link that no longer applies does not stay behind.

`console.projectId` (empty, or letters, digits, `_` and `-`, up to 64) makes the derived address open Horizon in that project,
`https://horizon.<baseDomain>/auth/switch/<projectId>/`; it has no effect on an explicit `console.url`, or where there is no derived address.
`console.label` (default `Open the console`) is the button text; it is cleared with the url. Nothing is rendered into any component:
only the CompositionDefinition's `statusDataTemplate` reads these values, so every spec renders as before. `hack/validate-console-link.py`
runs both expressions over each case.

`console.requiresAcr` (empty, or letters, digits, `.`, `_` and `-`, up to 64): the sign-in level set for this console, shown as
`status.urlRequiresAcr`. It is information for a portal and enforces nothing: whoever sets it also sets the rule in front of the
console. Empty (the default), there is no such field. `hack/validate-url-requires-acr.py` runs the expression.

### Open the console in one project, with single sign-on

`https://<horizon>/auth/switch/<projectId>/` opens Horizon in that project. A person who has no Horizon session yet reaches it through
single sign-on only when Horizon's sign-in page goes there by itself; otherwise the page asks for a password, and the project is lost:

```yaml
componentValues:
  horizon:
    conf:
      horizon:
        local_settings:
          config:
            raw:
              WEBSSO_DEFAULT_REDIRECT: true
              WEBSSO_DEFAULT_REDIRECT_PROTOCOL: openid   # the federation protocol's name in Keystone
              WEBSSO_DEFAULT_REDIRECT_REGION: https://keystone.example.com/v3   # Keystone's public address
              WEBSSO_DEFAULT_REDIRECT_LOGOUT: https://portal.example.com/   # where signing out leads
```

With these settings:

- **Horizon's password form can no longer be reached**, by anybody. Accounts with only a Keystone password keep the command line and the API.
- Somebody who is not a member of the project stays in their own, or lands in one of their own, and Horizon says the switch failed.
- Signing out of Horizon does not end the session at the identity provider: until that ends, the link signs in again without a password.

Measured with OpenStack 0.3.82, Keycloak and Chromium, with Horizon, Keystone, Keycloak and the portal at addresses
under one domain, two Horizon pods and one Keystone API pod (`componentValues.keystone.pod.replicas.api: 1`; the default of two was not measured).

## Server consoles close after 10 minutes

A server's console (noVNC, and the serial console where `console.console_kind` is `serial`) is closed 10 minutes after its
address was handed out, which is when Horizon's Console tab is loaded or `openstack console url show` is run. The Nova
chart sets `conf.nova.consoleauth.enforce_session_timeout: true`; Nova's own default leaves an open console open.

The user sees the console disconnect. Reloading the Console tab, or asking for the address again, opens a new one; the old
address is refused. What runs in the server is not touched, but a shell left logged in on its screen is still logged in
when the next console opens.

The platform changes the time, or switches the closing off, in the `Openstack` object:

```yaml
# only the platform may set this, where openstack-capabilities is installed
spec:
  componentValues:
    nova:
      conf:
        nova:
          consoleauth:
            token_ttl: 3600                  # seconds; the default is 600
            enforce_session_timeout: true    # false: an open console stays open
```

`token_ttl` is also how long a console address can be used to connect. With `false`, `accessEndLimitSeconds` (below)
refuses the order. The console of a bare-metal node that Ironic's own proxy serves is not closed by this setting.

## `accessEndLimitSeconds`: how long access can last after a sign-in is ended

State the limit once, in seconds. The umbrella then adds up the times an order configures and refuses to render when the
sum is over the limit, whoever changed which time. Not set (the default), nothing is checked and nothing changes.

```yaml
spec:
  accessEndLimitSeconds: 4500
```

**The sum** is the longest case, with each time used up to its last second:

| Part | Value | Default |
| --- | --- | --- |
| The sign-in session that can still give a new token. Only with OIDC. | `OIDCSessionMaxDuration` in `componentValues.keystone.conf.wsgi_keystone` | `28800` (mod_auth_openidc's own) |
| The Keystone token. Changing its scope keeps its end. | `componentValues.keystone.conf.keystone.token.expiration` | `43200` (the chart's) |
| A server console, when nova is selected. | `componentValues.nova.conf.nova.consoleauth.token_ttl` | `600` (Nova's own) |

`OIDCSessionInactivityTimeout` does not shorten it: use renews that time. A token or a session that is revoked earlier,
for example by Horizon's back-channel logout, ends earlier; the sum does not count on it. A time an order leaves out is
the component chart's default, which the umbrella takes from the charts (`files/access-end.json`, generated by
`hack/gen-access-end.py`).

**Also refused while a limit is set**, since access would then have no end that can be stated:

- users can make a trust. `componentValues.keystone.conf.policy` must set `identity:create_trust` to `"!"` (nobody), always:
  a trust does not end by itself. **The limit and Heat exclude each other**: Heat makes a trust for every stack, so an order
  that selects heat is refused. Some functions of other services stop too: see "Heat and trusts: what they need from
  Keystone" below;
- members can make other credentials that outlive a sign-in. Either `componentValues.keystone.oidc.memberLastingCredentials` is
  `false` (administrators still can, and the ConfigMap below then says so), or `conf.policy` sets
  `identity:create_application_credential`, `identity:ec2_create_credential` and `identity:create_credential` to `"!"`. A rule
  in `conf.policy` wins over the setting, so with the setting any of its four rules set there must be `"!"`. And
  `conf.keystone.auth.methods` must be set without `oauth1`;
- nova is selected and `conf.nova.consoleauth.enforce_session_timeout` is set to something other than true (the Nova chart's
  default is true): an open console would never close;
- a time is no whole number, or cannot be read: `OIDCSessionMaxDuration 0` (the identity provider decides), another
  `AuthType` than `openid-connect` (an access token's length is the identity provider's), an `Include`, an
  `OIDCMetadataDir` or a template expression in the Apache configuration, `pod.etcSources` of keystone or nova, a console
  time in another place of nova's values, other policy files than `conf.policy`.

Command-line clients with single sign-on need `AuthType auth-openidc`, so an order has either a limit or that sign-in. How
long their access token lasts is set at the identity provider and cannot be read here. See "Command-line clients with single
sign-on" below.

**What you see.** The message names the sum with its parts, the limit and the values to lower:

```text
access can last 43860 seconds after a sign-in is ended, over accessEndLimitSeconds 4500: 60 for the sign-in session
(OIDCSessionMaxDuration in conf.wsgi_keystone) + 43200 for the token (conf.keystone.token.expiration, the chart's
default) + 600 for a server console (conf.nova.consoleauth.token_ttl, the program's default). Lower ...
```

It is on the `Openstack` object, which shows `Ready=False`. Nothing is uninstalled: the running revision keeps running,
**with the times it had**, until the order is corrected. On a render that passes, the ConfigMap `openstack-access-end` holds
the limit, the sum, its parts and what is not counted. With a limit set, keystone and nova receive the times it was
checked with, and keystone the rules of `oidc.memberLastingCredentials` when that is `false`; setting it on a running installation can restart nova's pods once.

**What the limit does not count:**

- credentials made before the rules above were set: list and delete them once;
- application credentials, EC2 credentials and one-time-password seeds that administrators make, when
  `oidc.memberLastingCredentials: false` is what stops the members. Rules set to `"!"` stop administrators too;
- what a user leaves in the cloud or takes along: SSH keys and passwords inside servers, a cluster's certificates, addresses
  that need no sign-in (stack webhooks, queue addresses signed in advance, public containers). The ConfigMap lists them for
  the selected components;
- a local Keystone user, who can sign in again with the password: disable the user;
- a request already accepted, which its service finishes, and the seconds by which clocks differ;
- an image upload that is already running when access ends: it may finish, and it has no upper time limit of its own. The
  person cannot start anything new;
- a SPICE proxy of your own for Nova's `spice-direct` consoles, which Nova does not close;
- a Keystone image that behaves otherwise. The sum relies on Keystone keeping a token's end when the token's scope is
  changed; the umbrella cannot see whether an image of your own does.

A component held at an earlier version (an update not approved yet) gets the times when it moves to this version.

Only the platform may set, change or remove the field where `openstack-capabilities` is installed. An order placed without
it has no limit, so set it when the order is created.

## Heat and trusts: what they need from Keystone

An order that selects heat, also through a profile, is refused when Keystone's settings in
`componentValues.keystone.conf` leave Heat unable to work:

- `policy` sets `identity:create_trust` to `"!"` (nobody). Heat makes a trust in the person's own name for every stack, so no
  stack could be created. Leave heat out, or leave trusts allowed.
- `keystone.auth.methods` is set and leaves out `ec2credential`. Keystone 2026.2 then answers 503 to every address that is
  signed with an EC2 key, and alarms and machines use such addresses to report to a stack. Add `ec2credential`, or leave
  heat out. Without `methods` Keystone uses its own list, which has it.

`oidc.memberLastingCredentials: false` alone does not refuse trusts, so heat can be selected with it.

Other services use trusts for some functions only. They are not refused; with trusts refused, these functions do not work:

| Service | What does not work when trusts are refused |
| --- | --- |
| Aodh | An alarm with an action that starts with `trust+`, for example one that calls Heat. Other actions work. |
| Mistral | Creating a cron trigger or an event trigger. Workflows a person starts work. |
| Zaqar | A subscription whose subscriber starts with `trust+`. Other subscriptions work. |
| Freezer | Creating a job for a client that is registered as central. Jobs of other clients work. |
| Glance | Finishing an upload that runs longer than the person's token. Shorter uploads work. |

## `blueprintContract.ticketing.routing.queue`: the help desk queue

The instance publishes it as `status.ticketing.queue`, so that a portal can send a request raised from this composition to the
right team. Default `openstack-support`; an empty value counts as unset. The queue must also exist on the help desk.
`hack/validate-ticketing-queue.py` holds the default in the CompositionDefinition equal to the chart's.

## `componentValues.<name>` — per-component overrides

Per-component Composition `spec` overrides, keyed by component name. The value at
`componentValues.<name>` becomes that component's Composition `spec`, deep-merged; components
without an entry use chart defaults. `additionalProperties: false` applies to the component
**names**: an unknown component is rejected.

The umbrella passes each `componentValues.<name>` through as an open object, and the component's
**own Composition CRD** types and validates it, from `blueprints/<name>/chart/values.schema.json`.
The umbrella used to embed every component schema here; that validated nothing the component CRD
does not, and it multiplied the umbrella CRD's size by every version the CRD still serves (#209).
`hack/gen-componentvalues-schema.py` generates this shape (CI fails a stale one), and
`hack/umbrella-crd-size` fails CI if the generated umbrella CRD, times 4 served versions, would
exceed 1 MiB.

Besides `componentValues`, the umbrella fills in a few values itself, merged **under** each entry, so an explicit
`componentValues` value wins: the credential references (#228), the `tolerations` above, and, from 0.3.69,
`ceilometer.conf.notification_vhosts` (#285). The last lists the RabbitMQ vhosts ceilometer's notification agent
consumes: upstream's seven (ceilometer, cinder, glance, nova, keystone, neutron, heat), keeping only those a selected
component's rabbit-init creates. It reads each selected component's own `componentValues`: with
`manifests.job_rabbit_init: false` that component's vhost is left out (glance and keystone ship it off, so they appear
only with `true`; keystone also ships `manifests.secret_rabbitmq` off, and its rabbit-init runs only with both), and
an `endpoints.oslo_messaging.path` override is consumed under the vhost it names.

Each component exposes **every top-level key of its chart's `values.yaml`**, not a chosen subset:
`conf`, `pod`, `manifests`, `endpoints`, `network`, `images`, `labels`, `bootstrap`, `extraObjects`,
`jobs`, `secrets` and the rest. Declared fields under them are typed (`manifests.*` as booleans,
`labels.*.node_selector_{key,value}` as strings, `extraObjects` as a list of manifests, top-level
scalars by their default's type); any other key below them passes through untyped
(`x-kubernetes-preserve-unknown-fields`) instead of being pruned.
`hack/validate-component-schema-surface.py` fails CI if a chart grows a top-level key its schema
does not declare, if a subtree under one is closed, or if a declared scalar type does not accept
the chart's own default (#209). Up to 0.3.44 most of these keys were not exposed, and an override
of them was silently pruned by the Composition CRD.

Some of these keys belong to the platform, for example `images`. Only the umbrella's own controller and holders of the
ClusterRole `openstack-privileged-fields` can set or change them, and a chart refuses to render some of them unless the
platform allows it. Text fields are checked and quoted. A one-line value with a line break is refused. README, "Fields
that only the platform may set", lists every such key and who may set it.

Common shapes across components:

- `images.pull_policy` — `Always` \| `IfNotPresent` (default) \| `Never`.
- `pod.replicas.<service>` — integer 1..5 (default 1) for each service of that component
  (e.g. `keystone.pod.replicas.api`, `heat.pod.replicas.{api,cfn,engine}`,
  `designate.pod.replicas.{api,central,mdns,producer,sink,worker}`). Always 1: `cinder.pod.replicas.volume`,
  `cinder.pod.replicas.backup` and `manila.pod.replicas.share`, whose pods would share one fixed host name.

Notable per-component fields:

- **keystone**
  - `images.tags.keystone_api` — full image ref for the keystone-api container. OIDC federation
    needs `mod_auth_openidc`, which the default image does not ship: use
    `ghcr.io/krateo-blueprints/keystone-oidc:2026.2-ubuntu_resolute-0.3.0@sha256:6ec961b572690e9a6e232c806931a5342b3c056c0c6800656bab5c543371cccc`,
    the same OpenStack series as the
    chart's other keystone images (db-sync and bootstrap run those, so a different series would run
    keystone-api against a schema another release migrated, #229).
  - `network.api.node_port.{enabled,port}` — expose the API on a NodePort (30000..32767,
    default 30500); OIDC redirects run through the browser, so Keystone must be reachable at
    a public HTTPS hostname.
  - `conf.keystone.{auth.methods,openid.remote_id_attribute,federation,auto_provisioning}`,
    `conf.software.apache2.a2enmod`, `conf.wsgi_keystone` — OIDC federation overrides.
    Keystone runs under uWSGI (`conf.keystone_api_uwsgi`). Setting `conf.wsgi_keystone`, the Apache virtual host, runs it
    under Apache instead, which federation needs because mod_auth_openidc is an Apache module; only then do
    `conf.software`, `conf.security`, `conf.mpm_event` and `conf.wsgi_script` have an effect. The chart refuses an OIDC
    configuration without it, `openid`, `mapped`, `saml2` or `x509` in `conf.keystone.auth.methods` and a
    `remote_id_attribute` in any group of `conf.keystone` included.
    uWSGI serves four requests at a time. `harakiri` (60) starts the worker again when no request starts or ends for that
    many seconds, in practice when all four are stuck; the requests it holds are lost. One request stuck on the database
    beside healthy ones, the probes among them, is not ended and keeps its thread. To limit that, set
    `conf.keystone.database.connection_parameters: read_timeout=<seconds>&write_timeout=<seconds>`, which oslo.db adds to
    the database connection. The chart sets no such limit itself: the schema jobs read the same file, and one step of a
    migration may take longer. With LDAP, `connection_timeout` and `pool_connection_timeout` in `[ldap]` limit the
    connecting, not a slow answer; Keystone's default for both is no limit.
    The chart protects every federated sign-in address itself: names that begin with the claim prefix are reserved for
    the sign-in module, and Keystone reads them from the module's own variables (`OIDC-iss`, `OIDC-sub`) only. This is part
    of `wsgi.py`, the script Keystone is started with, also when `conf.wsgi_script` is set. So with federation the virtual
    host must name that script, `WSGIScriptAlias / /var/www/cgi-bin/keystone/wsgi.py`. The usual ways to start another one
    are refused (`WSGICallableObject`, `WSGIDispatchScript`, `WSGIHandlerScript`, `Include`); this stops mistakes, it is no
    complete check of an Apache config. `OIDCPassClaimsAs` must be `both`, the module's default, or `environment`, since
    Keystone reads the variables. `OIDCClaimPrefix` must be letters, digits, `-` and `_`, in double quotes
    or none; `"OIDC-"` is the one to use. Sign-in of command-line clients (`openstack` with `v3oidcdeviceauthz`,
    `v3oidcpassword` or `v3oidcaccesstoken`) needs a `<Location>` of its own with `AuthType auth-openidc`, see
    "Command-line clients with single sign-on" below. `AuthType openid-connect` is for browsers: it does not read the
    access token such a client sends.
    Rotating the keys that encrypt stored credentials (`manifests.cron_credential_rotate`, off by default): another rotation
    is refused within `jobs.credential_rotate.min_interval` seconds (3600) of the last one; 0 turns this off. A Job stopped
    at its very end can be shown as failed although the rotation is complete: the log of its next attempt then says when a
    rotation was completed, and nothing has to be done. Do not change a stored credential
    while the Job runs: Keystone reads all of them and writes them back, so a change made in between can be lost.
    An install that writes its own `conf.keystone.auth.methods` must have `ec2credential` in the list from 2026.2 on:
    without it Keystone answers 503 to EC2 and S3 token requests, and an order that also selects heat is refused.
    Free-form subtrees (`federation`, `wsgi_keystone`) carry preserve-unknown-fields because
    the upstream OSH conf tree does not round-trip cleanly through crdgen.
  - `oidc.clientSecretRef.{name,key}` and `oidc.cryptoPassphraseRef.{name,key}` — the Secrets
    holding mod_auth_openidc's client secret and its crypto passphrase (the key for its state and
    session cookies). Never put `OIDCClientSecret` or `OIDCCryptoPassphrase` in
    `conf.wsgi_keystone` (or `conf.security`, `conf.mpm_event`): values end up in the Composition
    CR, so the chart refuses to render either. With the references set, keystone-api reads
    `OIDC_CLIENT_SECRET` and `OIDC_CRYPTO_PASSPHRASE` from those Secrets and the chart renders
    `OIDCClientSecret ${OIDC_CLIENT_SECRET}` and `OIDCCryptoPassphrase ${OIDC_CRYPTO_PASSPHRASE}`
    in its own Apache file, which every VirtualHost inherits. Set each reference's name and key
    together, or neither.

    The passphrase is required whenever OIDC is configured (a `clientSecretRef`, or any OIDC
    directive in `conf.wsgi_keystone`): mod_auth_openidc 2.4.11 refuses to start without it and
    `apache2 -t` does not notice, so the chart fails the render instead of letting keystone-api
    crash-loop. Every keystone-api replica must use the same passphrase.

    Example, with both values generated once by External Secrets Operator Password generators in
    the release namespace:

    ```yaml
    apiVersion: generators.external-secrets.io/v1alpha1
    kind: Password
    metadata:
      name: keystone-oidc
      namespace: openstack
    spec:
      length: 48
      symbols: 0
      noUpper: false
      allowRepeat: true
    ---
    apiVersion: external-secrets.io/v1
    kind: ExternalSecret
    metadata:
      name: keystone-oidc-client
      namespace: openstack
    spec:
      refreshInterval: "0"
      target:
        name: keystone-oidc-client
      dataFrom:
        - sourceRef:
            generatorRef:
              apiVersion: generators.external-secrets.io/v1alpha1
              kind: Password
              name: keystone-oidc
          rewrite:
            - regexp:
                source: "^password$"
                target: client-secret
    ---
    apiVersion: external-secrets.io/v1
    kind: ExternalSecret
    metadata:
      name: keystone-oidc-crypto
      namespace: openstack
    spec:
      refreshInterval: "0"
      target:
        name: keystone-oidc-crypto
      dataFrom:
        - sourceRef:
            generatorRef:
              apiVersion: generators.external-secrets.io/v1alpha1
              kind: Password
              name: keystone-oidc
          rewrite:
            - regexp:
                source: "^password$"
                target: passphrase
    ```

    Each ExternalSecret runs the generator once and gets its own value. This example has not yet
    been applied to a live External Secrets Operator. In the Keystone spec:

    ```yaml
    oidc:
      clientSecretRef:
        name: keystone-oidc-client
        key: client-secret
      cryptoPassphraseRef:
        name: keystone-oidc-crypto
        key: passphrase
    ```

    **Keycloak reads the same Secret.** With keycloak-config-kog 0.4.9 or later, the
    KeycloakClient for Keystone lives in the same `openstack` namespace and points
    `spec.clientSecretRef` at `keystone-oidc-client` / `client-secret`. That keeps one generated
    value with no copy step. Never set the `krateo.io/connector-verbose` annotation on that
    KeycloakClient: Keycloak's client-list response carries confidential client secrets, and
    verbose dumps are not redacted.

    **Rotating the client secret takes two steps.**
    1. keystone-api reads `OIDC_CLIENT_SECRET` only when its container starts, so after the Secret
       changes, roll it: `kubectl -n openstack rollout restart deployment/keystone-api`. The chart
       cannot roll it for you on a Secret change: that needs a checksum of the Secret's value in
       the pod template, which means the render reading the secret, and this chart deliberately
       never does.
    2. Keycloak gets the new value only when the KeycloakClient's spec changes or the CR is
       recreated. A changed Secret alone is not drift for keycloak-config-kog. Trigger one of
       those in the same change.

    Until both steps are done, Keystone and Keycloak disagree and logins fail. Rotating the crypto
    passphrase needs only the keystone-api rollout, but it invalidates every state and session
    cookie made with the old one, so users in a login flow at that moment have to start again.
  - `oidc.caBundleRef.{kind,name,key}` — the identity provider's CA certificate (PEM), when its
    TLS is signed by a private CA, e.g. a Keycloak serving an in-cluster hostname. `kind` is
    `ConfigMap` (the default; a CA certificate is public, and cert-manager's trust-manager
    publishes ConfigMaps) or `Secret`. The chart mounts that object read-only at
    `/etc/keystone/oidc-ca` and renders `OIDCCABundlePath /etc/keystone/oidc-ca/<key>`, so
    mod_auth_openidc validates the IdP against it with TLS validation still on. Never write
    `OIDCCABundlePath` into `conf.wsgi_keystone`: the chart refuses it, so the path and the mount
    come from one place. Never set `OIDCSSLValidateServer Off` to reach a private-CA IdP.
    Set it, and `oidc.cryptoPassphraseRef`, only together with an OIDC configuration (an
    `oidc.clientSecretRef` or the Apache OIDC block): on its own the chart refuses it, because the
    directive it renders belongs to mod_auth_openidc, and Apache would refuse to start without that
    module loaded (#237).
    ```yaml
    oidc:
      caBundleRef:
        kind: ConfigMap
        name: keycloak-ca
        key: ca.crt
    ```
    The bundle is a whole-volume mount, not `subPath`, so the kubelet updates the file in the pod
    when the object changes, and mod_auth_openidc uses the new file on its next call to the IdP,
    with no restart: measured with the CA directory laid out as the kubelet writes it
    (`ca.crt -> ..data/ca.crt`, rotated by an atomic rename of `..data`), the same Apache process
    refused the IdP before the swap and reached it right after. So a CA rotation, e.g. by
    trust-manager, needs no keystone-api rollout. Also measured in the
    keystone OIDC image (mod_auth_openidc 2.4.11) with `OIDCSSLValidateServer On`: with the CA
    that signed the IdP's certificate, the token request went through; with an unrelated CA, or
    with no `caBundleRef`, mod_auth_openidc refused it (`SSL certificate problem: unable to get
    local issuer certificate`) and never reached the IdP.
  - `oidc.memberLastingCredentials` (boolean, default `true`) — who may create application credentials,
    EC2 credentials and one-time-password seeds in Keystone. `true` keeps Keystone's own rules: everybody,
    each for themselves. `false` lets only administrators create them; everybody else is refused with HTTP
    403. It needs no OIDC configuration.
    ```yaml
    spec:
      componentValues:
        keystone:
          oidc:
            memberLastingCredentials: false
    ```
    With `false` the chart adds four rules to Keystone's `policy.yaml`; a rule of the same name in
    `conf.policy` wins:
    ```yaml
    "identity:create_application_credential": "rule:admin_required and user_id:%(user_id)s"
    "identity:ec2_create_credential": "rule:admin_required"
    "identity:create_credential": "rule:admin_required"
    "identity:update_credential": "rule:admin_required"
    ```
    The rules cover creating a credential and replacing its content. Existing credentials are not touched,
    and their owners can still list and delete them. Changing the value rolls keystone-api.

    **Open point: trusts.** `identity:create_trust` is not one of the rules, so everybody can still create a
    trust. Heat creates one in the person's name for every stack: with trusts refused, creating a stack
    failed with HTTP 500 (tested on kind). An install without Heat can set `"identity:create_trust": "!"` in
    `conf.policy`, which refuses trusts to everybody; an order with heat is then refused. "Heat and trusts: what they
    need from Keystone" lists what other services lose. `accessEndLimitSeconds` requires
    that, and accepts `false` here in place of `"!"` for the other rules.
- **horizon**
  - `network.dashboard.service.type` — `ClusterIP` (default) \| `NodePort` \| `LoadBalancer`.
  - `network.dashboard.service.annotations` — string map for cloud LB controls.
  - `network.node_port.port` — the port number with `type: NodePort` (default 31000). It must be free in the whole cluster.
  - `conf.horizon.local_settings.config.auth` — WebSSO overrides (preserve-unknown-fields).
  - `conf.horizon.local_settings.config.cache_connect_timeout`, `cache_timeout` and
    `cache_dead_timeout` — time limits of Horizon's memcached client, in seconds (defaults 2, 3 and 5;
    fractions allowed, above 0): for opening a connection, for each send or receive on an open one, and
    before memcached is tried again after a worker has left it out for failing. While memcached is
    unreachable, requests answer with an error page within the limits instead of waiting, and a worker
    can take up to about twice `cache_dead_timeout` to use memcached again once it is back. Written only
    with Django's `PyMemcacheCache` as `cache_backend`; an order with its own `local_settings` template
    gets only what that template says.
  - `conf.horizon.local_settings.config.session_engine` — `django.contrib.sessions.backends.db`
    (default since this release): sessions live in Horizon's MariaDB, in the `django_session`
    table that the `horizon-db-sync` hook's `manage.py migrate` creates. Changing the engine
    logs every Horizon user out once.
  - `conf.horizon.backchannel_logout.*` — the OIDC back-channel logout receiver, off by default.
    With `enabled: true` and `issuer`, `audience`, `jwks_url` and `forward_url` set, Horizon
    serves `POST /auth/backchannel-logout/`. Keycloak's back-channel logout URL for Keystone's
    OIDC client is `http://horizon-int.<namespace>.svc:80/auth/backchannel-logout/`. A valid
    logout token ends **every** Horizon session of that user: matching is on the token's `sub`,
    not on the Keycloak session. Each session's Keystone tokens are revoked with Horizon's
    service credentials and its row is deleted. The token is then forwarded to mod_auth_openidc
    on Keystone (`forward_url`: Keystone's `OIDCRedirectURI` path plus `?logout=backchannel`).
    The answer is 200 only if the forward returned 2xx and every revocation succeeded. An
    invalid token gets 400 and changes nothing. Each value is documented in the horizon
    chart's `values.yaml`. Keystone's mapping must take `user.id` from the OIDC `sub`, because
    Horizon records the user's federated `unique_id` at login and compares it with `sub`.
- **neutron** — `network.interface.tunnel` — host NIC used as the VXLAN tunnel endpoint. Default empty: the
  OVS agent uses the interface of the route to `network.interface.tunnel_network_cidr` (`0/0`, the default route).
  Set it only when tunnel traffic must leave through another NIC.
- **ironic** (bare metal)
  - `pod.replicas.{api,conductor}`.
  - `labels.conductor.{node_selector_key,node_selector_value}` — the conductor uses
    `hostNetwork` for PXE/TFTP/HTTP-boot and must land on a node attached to the provisioning
    network (default `openstack-control-plane=enabled`).
  - `network.pxe.{device,neutron_provider_network,neutron_subnet_cidr,neutron_subnet_gateway,neutron_subnet_alloc_start,neutron_subnet_alloc_end}`
    — the provisioning network (default NIC `ironic-pxe`, provider network `ironic`, CIDR
    `172.24.6.0/24`).

Set `spec: {}` (or omit `componentValues.<name>`) to use the validated defaults.

### `componentValues.glance.volume.size`: the image store (0.3.71)

- **A new install:** the `glance-images` claim requests `volume.defaultSize`, which is `10Gi`. It was `2Gi` until 0.3.70,
  and one duplicate upload of manila's 952 MB service image filled that store and stalled an upgrade (#295).
- **An existing claim keeps its size on every upgrade.** The chart reads the live claim and renders its own request.
- **To grow it:** set `volume.size`, which is empty by default and the user's alone. The claim is raised to it and never
  lowered, since a claim cannot shrink. A new install requests it instead of `defaultSize`.
- **Expansion must be allowed.** Growing an existing claim needs its StorageClass to set `allowVolumeExpansion: true`.
  Otherwise the API server refuses the patch and glance's upgrade fails; unset `volume.size` to recover.
- **Validation:** both values are schema-validated storage quantities, such as `10Gi`.
- **`volume.class_name`** picks the StorageClass for a new claim (`default` is the cluster's default class). It cannot
  change on an existing claim.

The commands that check the class are in the README section "Upgrading to 0.3.71 or later".

### `componentValues.glance.conf.glance_api_uwsgi.uwsgi`: uploads side by side

An upload or a download of an image holds one thread of glance-api to its last byte. Uploads side by side were tested with images
on a volume (`storage: pvc`, the default) and with images in Ceph (`glanceStore: rbd`, 2027-01-01: 16 uploads of 256 MiB at once all
arrived). In Ceph, uploads that do not state their size were tested up to 8 side by side.

| Field | Default | What it does |
|---|---|---|
| `threads` | `16` | Requests one process serves at the same time. When all are taken, further requests wait; see below for more than 30 s. |
| `processes` | empty | Number of processes; empty takes `componentValues.glance.conf.glance.DEFAULT.workers` (`1`). One more costs about 240 MiB, of the container's 2 GiB. |
| `chunked-input-limit` | `4194304` | Largest chunk of an upload in bytes. A client should stay at least 4 KiB below it: uwsgi may refuse a chunk that is closer to the limit. `python-glanceclient`, and so nova's snapshots, sends 1 MiB. |
| `stats` | `127.0.0.1:1717` | uwsgi's stats listen on the loopback address, since only the container reads them: the liveness probe does. Only the platform may set this field where `openstack-capabilities` is installed (README, "Fields that only the platform may set"). `127.0.0.1:<port>`, `0.0.0.0:<port>` or null; anything else is refused. With null the probe asks `/healthcheck` alone, and uploads on every thread get the container restarted. |

**A chunk that is too large.** The client sees a broken connection (`ConnectionError` in Python) or an HTTP 500, and the image stays
`queued`. glance-api's log says "unable to receive chunked part" (2026.1) or "Client disconnected during chunk" (2026.2), although the
client did not disconnect. Send smaller chunks or raise `chunked-input-limit`.

**Every thread taken for more than about 30 s.** Readiness fails three times, and glance-api leaves its Service. With one pod, the
default, new requests are then refused, not only delayed, until a transfer ends; running transfers go on and nothing is restarted.
Example: 20 compute nodes fetch a large image for the first time; 16 are served, and the other 4 are refused and try again as often as
nova is set to. If that can happen, raise `threads`, or `processes`. More pods (`pod.replicas.api`) need an image store that several
pods can use at once, which the default volume is not.

**The liveness probe** restarts glance-api when a thread is free and `/healthcheck` gets no answer, or when uwsgi itself does not answer.
It reads `stats` over HTTP and counts free threads, so while `stats` is set, `stats-http` must be `true` and `cheaper` (processes started
on demand) must not be set: the chart refuses to render otherwise and says so. With more than one process, it does not notice one that
hangs while another answers.

### TLS to the database and to RabbitMQ

Both are off by default, and neither has been tested on a cluster. A switch without the values it needs is refused, with their names.

| You want | Set under `componentValues.<service>` |
|---|---|
| TLS to MariaDB | `tls.oslo_db: true` and `endpoints.oslo_db.host_fqdn_override.default.tls.issuerRef` (`name` and `kind` of a cert-manager issuer). The chart requests the client certificate, and the database address gets the TLS options. |
| TLS to RabbitMQ | `tls.oslo_messaging: true`, the same `issuerRef`, `endpoints.oslo_messaging.port.https.default` (the management API with TLS, 15671 in RabbitMQ), `endpoints.oslo_messaging.port.amqp.default` (the TLS port), and under `conf.<service>.oslo_messaging_rabbit`: `ssl: true`, `ssl_ca_file`, `ssl_cert_file` and `ssl_key_file` (`ca.crt`, `tls.crt` and `tls.key` in `/etc/rabbitmq/certs`). |

MariaDB and RabbitMQ need a server certificate of their own for this; the charts here do not switch it on. CloudKitty refuses
`tls.oslo_db`. Services that send no messages, or whose chart has no such setting, refuse `tls.oslo_messaging`. Many of these fields
can be set by the platform only (README, "Fields that only the platform may set").

### Fields that are new with OpenStack 2026.2

| Field | Default | What it does |
|---|---|---|
| `conf.<name>_api_uwsgi.uwsgi` | 1 process, 4 threads | The API server of most services. `threads` is the number of requests one process serves at a time. |
| `manila.pod.split_share_backends` | `false` | One StatefulSet per share backend. |
| `manila.network.share.openvswitch` | `true` | Mounts the node's `/run/openvswitch`. Set it to `false` on nodes without Open vSwitch. |
| `skyline.conf.nginx.catalog_refresh_seconds` | `60` | How often Skyline reads Keystone's catalog again. |
| `horizon.conf.horizon.local_settings.config.default_service_regions` | empty | The region a service opens in; each entry needs `service` and `region`. |
| `masakari.manifests.host_monitor` | `false` | Watches the compute nodes through Kubernetes. Its service account may then list the nodes of the whole cluster. |
| `neutron.manifests.deployment_periodic_worker` | `true` | Neutron's tasks that run by the clock, such as moving networks away from a dead DHCP agent. |

## Command-line clients with single sign-on

The `openstack` client sends an access token of the identity provider. In `componentValues.keystone.conf.wsgi_keystone`,
add one line before `<VirtualHost>` and one section inside it. Here Keystone's identity provider is `platform` and its
protocol `openid`:

```apache
OIDCOAuthVerifyJwksUri https://keycloak.example.com/realms/main/protocol/openid-connect/certs
<VirtualHost *:5000>
  ...
  <Location "/v3/OS-FEDERATION/identity_providers/platform/protocols/openid/auth">
    AuthType auth-openidc
    Require claim aud:openstack-keystone
  </Location>
</VirtualHost>
```

- `OIDCOAuthVerifyJwksUri` is the address of the provider's public keys (`jwks_uri` in its discovery document). No secret
  is needed.
- `Require claim aud:` names the audience an access token must be made out to. Keep it: without it, an access token made
  for any other application of the same identity provider also signs the person in to OpenStack. Do not add
  `Require valid-user` beside it, since one matching `Require` line is enough for Apache.

At the identity provider, give command-line clients a client of their own. In Keycloak:

- "Client authentication" is off: the client has no secret.
- "OAuth 2.0 Device Authorization Grant" is on, for `v3oidcdeviceauthz`.
- A mapper of type "Audience" adds the custom audience `openstack-keystone` to the access token and not to the ID token.
  Use a name that is no client's ID.
- The access token carries every claim the mapping in Keystone uses, for example the groups.

The person's `clouds.yaml`:

```yaml
clouds:
  team:
    auth_type: v3oidcdeviceauthz
    identity_api_version: 3
    auth:
      auth_url: https://keystone.example.com/v3
      identity_provider: platform
      protocol: openid
      client_id: openstack-cli
      discovery_endpoint: https://keycloak.example.com/realms/main/.well-known/openid-configuration
      code_challenge_method: S256
      project_name: team
      project_domain_name: sso
```

If the addresses use a private certificate authority, add `cacert: <path of its certificate>` beside `auth_type`.

| `auth_type` | How the person signs in |
| --- | --- |
| `v3oidcdeviceauthz`, recommended | The program prints an address. The person opens it in a browser, signs in and approves. The password does not pass through the program. |
| `v3oidcpassword` | With `username` and `password` in the program. In Keycloak it needs "Direct access grants". The program requires a `client_secret` that is not empty, also for a client without a secret: write any text, for example `not-used`. Keycloak ignores it. |
| `v3oidcaccesstoken` | With an `access_token` the person already has. |

**Ending access.** Keystone accepts an access token until it ends and does not ask the identity provider about it. A person
who is blocked there can therefore still get a Keystone token with an access token they hold. Keep the life of access tokens
short at the identity provider. Through this sign-in, access can last after a block for the life of the access token plus
`componentValues.keystone.conf.keystone.token.expiration`, plus the time of a server console when nova is selected.
`accessEndLimitSeconds` cannot be set together with this section.

A proxy of your own in front of Keystone must send `X-Forwarded-Proto` and the public host name. Without them, signing in
with a browser answers 500.

## Upgrading an install that already uses OIDC

Until the keystone chart gained `oidc.clientSecretRef` and `oidc.cryptoPassphraseRef`, the only
way to configure OIDC federation was to write `OIDCClientSecret` and `OIDCCryptoPassphrase` as
literals in `componentValues.keystone.conf.wsgi_keystone`. The chart now refuses those literals,
so **an install that has them fails to render on upgrade**. It also refuses OIDC without
`conf.keystone.openid.remote_id_attribute` (step 4). Under Krateo, the keystone component's
Composition goes to a failed state, and the release stays on the old version until the values
are fixed. Do these steps in one change, before or together with the version bump:

1. **Create both Secrets with the values you use today**, not freshly generated ones, in the
   release namespace (`openstack` by default). The Keycloak client still holds the current client
   secret, and live state and session cookies are encrypted with the current passphrase. New
   values would break logins until Keycloak is updated, and would end every session. Write each
   value to a file first, so it never lands in your shell history:

   ```sh
   kubectl -n openstack create secret generic keystone-oidc-client \
     --from-file=client-secret=./client-secret.txt
   kubectl -n openstack create secret generic keystone-oidc-crypto \
     --from-file=passphrase=./passphrase.txt
   rm ./client-secret.txt ./passphrase.txt
   ```

   The file must hold exactly the value, with no trailing newline (`printf '%s' … > file`).
2. **Set both references** in `componentValues.keystone`:

   ```yaml
   oidc:
     clientSecretRef:
       name: keystone-oidc-client
       key: client-secret
     cryptoPassphraseRef:
       name: keystone-oidc-crypto
       key: passphrase
   ```

3. **Delete the `OIDCClientSecret` and `OIDCCryptoPassphrase` lines** from
   `componentValues.keystone.conf.wsgi_keystone`, in the same change as step 2. Keep every other
   OIDC directive.
4. **Set `remote_id_attribute` in `[openid]`**, if it is not set already, and remove it from
   `[federation]` if it is there:

   ```yaml
   conf:
     keystone:
       openid:
         remote_id_attribute: OIDC-iss
   ```

   `OIDC-iss` is the variable in which mod_auth_openidc gives Keystone the issuer with `OIDCClaimPrefix "OIDC-"`; use the
   matching name if your prefix differs. Write the remote types of the mapping the same way, `OIDC-sub` or `OIDC-groups`.
   The issuer and the claims are read from the module's own variables. Use the module's variable names (`OIDC-iss`), not
   names that start with `HTTP_`: the chart refuses those here, and a mapping that uses `HTTP_OIDC_...` finds nothing. So change `HTTP_OIDC_SUB` to `OIDC-sub`, and the others likewise.

   Without `remote_id_attribute`, Keystone does not compare the token's issuer with the identity provider's `remote_ids` (`validate_idp` in keystone 2026.1 returns early), so
   `remote_ids` constrain nothing and nothing logs it above debug level. `[federation]` is only
   Keystone's fallback; the chart keeps the setting in one place, the group named after the
   protocol id `openid`. The Keystone `FederationProtocol` (openstack-keystone-operator-kog) has
   no field for it, so the keystone conf is where it lives.
5. **Apply the change** (the `Openstack` Composition, with the new version if you are upgrading).
   keystone-api restarts with both values read from the Secrets. Logins and existing sessions
   carry on.
6. Optionally, move Keycloak's client onto the same Secret (keycloak-config-kog 0.4.9 or later,
   `spec.clientSecretRef` → `keystone-oidc-client` / `client-secret`, see the keystone entry
   above), and later rotate it as described there.

If you skip this, the render fails with one of these messages. Helm prefixes each with
`execution error at (keystone/templates/…)`:

- a literal still in the config:
  `conf.wsgi_keystone carries an OIDCClientSecret directive: a secret in values is readable by
  anyone who can read the Composition CR. Remove it and set oidc.clientSecretRef /
  oidc.cryptoPassphraseRef (name, key) to a Secret instead; the chart then renders the directive
  itself. See docs/configuration.md, section "Upgrading an install that already uses OIDC".`
  (or the same for `OIDCCryptoPassphrase`);
- the literals removed but no passphrase reference:
  `OIDC is configured (oidc.clientSecretRef, or OIDC directives in the Apache config) but
  oidc.cryptoPassphraseRef is not set: mod_auth_openidc refuses to start without
  OIDCCryptoPassphrase, so keystone-api would crash-loop. Set oidc.cryptoPassphraseRef (name, key)
  to a Secret. See docs/configuration.md, section "Upgrading an install that already uses OIDC".`
- no `remote_id_attribute` in `[openid]`:
  `OIDC is configured (oidc.clientSecretRef, or OIDC directives in the Apache config) but
  conf.keystone.openid.remote_id_attribute is not set: Keystone then skips checking the token's
  issuer against the identity provider's remote_ids (keystone.federation.utils.validate_idp
  returns early), so remote_ids bind nothing. Set it to the request variable that carries the
  issuer, OIDC-iss with OIDCClaimPrefix "OIDC-". See docs/configuration.md, section
  "Upgrading an install that already uses OIDC".`;
- `remote_id_attribute` in `[federation]`:
  `conf.keystone.federation.remote_id_attribute is set: Keystone reads it only when the
  protocol's own group has none, so two places would decide which identity provider a token came
  from. Set conf.keystone.openid.remote_id_attribute instead and remove this one. See
  docs/configuration.md, section "Upgrading an install that already uses OIDC".`
- a header's name in `remote_id_attribute`:
  `conf.keystone.openid.remote_id_attribute is HTTP_OIDC_ISS: names that begin with HTTP_ are request headers. Set it to the
  variable in which the sign-in module itself gives the issuer, OIDC-iss with OIDCClaimPrefix "OIDC-", and write the remote
  types of the mapping the same way. See docs/configuration.md, section "Upgrading an install that already uses OIDC".`

## `monitoring` — metrics and alerts (#312)

```yaml
spec:
  monitoring:
    enabled: true
```

On, the umbrella makes these changes:
- It adds the `openstack-monitoring` component after keystone and mariadb.
- It adds its credential root, `openstack-credential-identity-user-openstack-exporter`.
- It sets `krateo.exporterUser` on mariadb. That adds a Job creating the exporter's MariaDB user for any host, with
  PROCESS, BINLOG MONITOR and SLAVE MONITOR only. The StatefulSet is unchanged, so the database does not restart.

The component runs:
- openstack-exporter 2.0.0-alpha;
- a standalone mysqld-exporter v0.21.0;
- one OpenTelemetry collector, which scrapes both exporters, and RabbitMQ's `/metrics/detailed` when rabbitmq is
  selected, and exports OTLP to `otlpEndpoint`.

Its alert-provider `Alert` CRs:
- go to the release namespace (alert-provider reconciles Alerts in every namespace);
- are rendered only for selected components;
- are defined in `blueprints/openstack-monitoring/chart/files/alerts.yaml`;
- each link a runbook under `docs/runbooks/` and have a scrape-down companion.

Values the umbrella sets on the component (an explicit `componentValues.openstack-monitoring` entry wins):

| Component value | Set to |
| --- | --- |
| `openstack.components` | the umbrella's selection |
| `collector.otlpEndpoint` | `monitoring.otlpEndpoint` |

With `enabled: true` on a cluster that does not serve alert-provider's Alert and Metric CRDs, the umbrella refuses,
naming alert-provider (`templates/monitoring-precondition.yaml`). `hack/validate-openstack-monitoring.py` is the gate.
Not measured on a cluster yet (2026-11-18): see the README's "Monitoring" section for what that leaves open.

## `blueprintContract` (contract v2)

The blueprint integration descriptor (published as the ConfigMap `<name>-blueprint-descriptor`, label `krateo.io/blueprint-descriptor`, data key `blueprintContract.yaml`). The v1 key `serviceContract` was retired in 0.3.76; a Composition created earlier still stores it and the render ignores it. Chart defaults are authoritative; deployments override
only environment-specific fields (URLs, realm). An order sets the sections it changes and leaves the others out; the
chart's values fill them in. The sections: `version`, `blueprint`, `identity`, `roleMapping`, `sso`, `usage`, `health`,
`tagging`, `ticketing`. `capabilities` is in the chart's values too, as a generated copy that a deployment cannot change.

**Addresses.** `sso` addresses under `*.example.com` are placeholders in the values and are never published. The descriptor
replaces them with the installation's own:

- `sso.deepLink`: `console.url` when it is set, otherwise, with `publicEndpoints` on and Horizon selected,
  `https://horizon.<baseDomain>/auth/switch/{project}/`;
- `sso.logout.backchannelLogoutUrl`: `<console.horizonUrl>/auth/backchannel-logout/` when `console.horizonUrl` is set;
  otherwise, with `publicEndpoints` on and Horizon selected, `https://horizon.<baseDomain>/auth/backchannel-logout/`.
  Either only while Horizon's sign-out receiver is on.

`console.horizonUrl` is for an installation whose `console.url` is on another host, for example a sign-in address. It gives
an address only where something answers: with Horizon not selected, or its sign-out receiver
(`componentValues.horizon.conf.horizon.backchannel_logout.enabled`) off, there is no logout address and so no descriptor.
The same holds for `publicEndpoints`, and for every logout mode: with mode `saml-slo` the descriptor is published with the contract's
`sloUrl`, and without a `backchannelLogoutUrl` where nothing answers it. An address set in the contract is published as given.

An address whose host is under `example.com` counts as not set, wherever it comes from: the contract (`sloUrl` too),
`console.url`, `console.horizonUrl` or `publicEndpoints.baseDomain`. It is never published.

**Without both addresses no descriptor is published.** Enable `publicEndpoints` with a `baseDomain`, Horizon among the
components and its sign-out receiver on, or set `console.url` together with `console.horizonUrl` or `blueprintContract.sso.logout.backchannelLogoutUrl` (`console.url` alone is
not enough: contract v2 requires the logout address too). The ConfigMap `<release>-descriptor-not-published` exists exactly
then, in the order's namespace and in its `status.managed`, and its `reason` says what is missing:
`kubectl -n <namespace> get configmap -o name | grep descriptor-not-published` finds it. In an order the Helm release is
the order's name with a suffix core-provider adds, for example `openstack-47625wx7`. Helm's `NOTES.txt` says the same. An
upgrade from a release that published a descriptor without these addresses removes the ConfigMap. `status.url` and
`status.ticketing.queue` do not depend on the descriptor.

An address you set to anything else is published as it is. The chart declares no step before the redirect (`preRedirect`):
nothing rescopes a token. Set `blueprint.owner` and `ticketing.routing.queue` to names that exist where you install.

**Events and alerts: none.** This blueprint records no `Event` of the OpenStack services on the instance, neither for events
nor for alerts; health and usage are what the platform receives. The events the instance page shows are those of the
Composition itself. The optional `monitoring` component creates alert-provider `Alert` resources, which show on the portal's
alerts page and are not recorded on the instance.

**Who may set it.** The platform, except `ticketing.category`, `ticketing.subcategory` and
`ticketing.routing.defaultPriority`, which are open to whoever may order. The last two need `ticketing.category` beside
them. Open fields outside the contract (`console.url`, `publicEndpoints`, Horizon's sign-out receiver, the component list)
still decide the descriptor while the contract holds the chart's placeholder addresses: README, "Fields that only the
platform may set".

`identity.keycloak.client.realmRef` is unset by default, which means the organisation's realm; set it only for another realm.

| Key | Shape | Purpose |
| --- | --- | --- |
| `version` | `"v2"` (const) | Contract version. |
| `blueprint` | `{name, displayName, description?, owner?}` | DNS-1123 identifier + display metadata. |
| `identity.keycloak` | `{client, groupsMapper, idpBroker?}` | Keycloak client (`clientId`, `realmRef?`, `protocol`), groups mapper (`claim`, `fullPath`), optional IdP broker (`alias`, `providerRef?`). |
| `roleMapping[]` | `{cmpRole, nativeRole, scope?, description?}` | **Mandatory**, min 1 — maps CMP roles/capabilities to native OpenStack roles. |
| `capabilities[]` | see [api](./api.md) | **Not a value of this chart (#232).** Atomic permissions; each renders an aggregation-labeled ClusterRole, ABAC ones additionally a ValidatingAdmissionPolicy and binding. The per-cluster chart `openstack-capabilities` owns the set (its `values.yaml`) and renders them; `values.yaml` and the descriptor carry a generated copy, and a Composition that sets this key to anything else is refused. See the README's "Capability roles and guards". |
| `sso` | `{deepLink, logout}` | Context deep-link (`urlTemplate` with `{org}/{tenant}/{namespace}/{project}`, optional `preRedirect`) + logout (`oidc-backchannel` default, or `saml-slo`). |
| `usage` | `{interval, metrics[]}` | UsageRecord emission declaration; each metric `{name, unit, kind: gauge\|counter\|capacity, dimensions?}`. |
| `health` | `{interval, source}` | Normalized health emission mapped to `OK\|Warning\|Critical\|Unknown`; `source.type` is `endpoint`\|`metric`\|`adapter`. |
| `tagging` | `{native, remediation?, keyPattern?, maxTagsPerResource?}` | Tag support declaration. |
| `ticketing` | `{category, subcategory?, routing?}` | Support-ticket classification and routing hints. |

The full JSON schema (including the `capability` and `policyRule` definitions and the
conditional `allOf`/`if`/`then` constraints) is documented in [api](./api.md).

## `contractEmitter` (removed in 0.3.68)

The chart no longer emits usage or health. The CMP's single emitter of the `blueprintContract`
usage and health is [krateo-platformops/cmp-usage-collector](https://github.com/krateo-platformops/cmp-usage-collector): it reads each OpenStack from the parent with a
read-only reader user, so the tenant cannot reach the reporting path. Both emitters running
would double-count usage.

`contractEmitter.enabled: false` is still accepted, so a Composition created before 0.3.68
keeps validating. `enabled: true` or any other key is refused by the schema, and `enabled:
true` also by the render, so a value that would do nothing never looks like it runs.

## Invariants

- **One namespace per installation** — every Composition of one install shares a namespace;
  cross-component references resolve by fixed Service DNS name.
- **Deterministic + hook-free** — each blueprint chart renders byte-identically on repeat and
  emits no Helm hooks; CI enforces both (see [release](./release.md)). Do not reintroduce
  `randAlphaNum`/`uuidv4`/`now` into a rendered manifest.
- **`componentValues` schema in sync** — regenerate with
  `python3 hack/gen-componentvalues-schema.py` after any component schema change and commit
  the result, or CI fails.
