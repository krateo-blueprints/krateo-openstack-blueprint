# check-orders-render

Renders the `Openstack` orders of a cluster with a release's charts before the platform moves to that release, in a Job
on that cluster. For each order and component it says whether the charts render or refuse it, and never shows a value of
an order:

```text
check-orders-render: run 5f0c1e2a; charts 0.3.89; bundle sha256 4b1d...; helm v3.22.2; platform settings not read (a field the platform allows is reported as refused); 3 orders
control: helm refuses a null default its chart's schema does not allow, as v3.22.2 does
namespace team-a: 1 orders
namespace team-b: 2 orders
check-orders-render-control/control-renders openstack renders
...
control: passed (one order renders, one is refused, as they must be)
team-a/cloud read at v0-3-89
team-a/cloud openstack renders
team-a/cloud keystone renders
team-b/dev read at v0-3-89
team-b/dev rabbitmq refused: spec.conf.enabled_plugins.0 [pattern]
team-b/lab read at v0-3-89
team-b/lab openstack refused: spec.componentValues.keystone.conf.<key>.<key> [lineBreaks]
note: "renders" means helm renders the charts. What needs the cluster, the API server's validation and admission policies are not covered: README.md, "What renders does not mean"
summary: 3 orders, 1 render, 2 refused, 0 not measured
```

- A field path shows a key only when the chart's schema declares it, or as a list index where the schema has a list.
  Any other key shows as `<key>`.
- The rule is the name the render check gives in brackets, `registry` for an image from another registry, or a JSON
  Schema keyword (`pattern`, `type`, `enum` and so on).
- `refused: message withheld` is a refusal it cannot read this way, with the template it came from when that is a file
  of the chart.
- `refused` is said only when helm's error is one of the chart: its values schema, or an error in one of its template
  files. When helm is killed, runs out of space or time, or fails in any other way, the line is `not measured`: nothing
  is known about the order.
- An order counts as refused when any of its renders is, and as `not measured` when any render gave no answer and none
  was refused.
- Exit 0 when every order was measured, whatever was found. Exit 2 when an order was not measured, a control failed, or
  a namespace has no order (`--allow-empty` allows that).
- A result that is not whole, because writing it was cut off (no space, no memory) or the check failed in a way it does
  not foresee, starts with `INCOMPLETE: not every order was measured`, ends with exit 2, and has no line of any order and
  no closing lines: none of its orders counts as measured. Run it again.

Two control orders are built in. One must render and one must be refused; if either does otherwise, the run stops with
exit 2 and every order is `not measured`: a check that refuses nothing proves nothing.

## What renders does not mean

`renders` does not mean that the update goes through. The renders run offline (`helm template`), without the cluster.
Not covered:

- **Refusals that need the live cluster.** A `lookup` finds nothing here, so a chart's check of the cluster passes
  unseen: the labels and number of nodes, the CRDs of the External Secrets Operator, the monitoring stack, Gateway API,
  cert-manager and the operators, the external networks' older CRDs, the right to read Ceph's objects, a running
  credential rotation, Glance's images on a claim. The one lookup it replaces is the platform's ConfigMap of allowed
  fields (`krateo-system/openstack-platform-limits`), with `--platform-settings read`.
- **The API server's validation.** The new release's CRDs, their schemas and their defaults, for the order and for each
  component's object, and the validation of every rendered object.
- **Admission policies** and webhooks.
- **Components held back**: one that stays at its earlier version, or on its live values, until its migration is
  approved is rendered here with the new release's.
- **The release's name.** The platform can add a suffix to it; here it is the order's name.
- **What the update does**: whether it restarts, replaces or deletes something.
- **Fields the order's own version does not know.** Each order is read at the version its
  `krateo.io/composition-version` label names, and the result says which. An order without that label, or with one that
  is not served any more, is `not measured`.

`global`: core-provider adds an object `global` to the values of an order and of each component (`InjectGlobalValues`,
`helm/utils/values.go` line 45 in krateo-platformops/plumbing v1.149.3, called in
`go/composition-dynamic-controller/internal/composition/composition.go` line 781 at core-provider 2.13.194). The check
adds the same keys to every render. The object's uid and the platform's namespace are made up; no chart of this
repository reads any of these keys.

## The helm it renders with

The check needs the helm version core-provider uses: the line `helm.sh/helm/v3` of
`go/composition-dynamic-controller/go.mod` in krateo-platformops/core-provider (line 26 at 2.13.194), at the tag you
run. The check is made for v3.22.2, which core-provider has from 2.13.194 to 2.13.206. If your tag has another one,
change `HELM_PIN` in `check_orders_render.py`, the default of `--helm-image` in `manifests.py` and the digest below.

Another helm can validate a schema or treat a null differently, so the check does not run with one: the result starts
with `not measured: helm vX, the check needs v3.22.2 (core-provider's)`, and every order is `not measured`. A known
case: a chart whose own default is null in a field its schema wants as a string. v3.22.2 keeps the null and refuses the
chart; v4.3.3 drops the null first and renders it. Every run renders one such small chart, and a helm that names itself
v3.22.2 and renders it stops the run.

One difference remains with the same version: core-provider passes the values to the library as a map, the check as a
JSON file. A whole number then reaches a template as float64 here and as int64 there, so a template that prints a number
unformatted can render differently. The render check itself takes a number of either kind alike.

## Running it

From a machine with helm, kubectl and python3, helm access to the published charts, and the rights of an administrator
of the cluster:

```sh
hack/check-orders-render.sh --context <context> --version 0.3.89 \
  --orders-namespace <ns> [--orders-namespace <ns>...] \
  --image-digest sha256:<digest of docker.io/alpine/k8s:1.37.4> \
  --helm-image-digest sha256:<digest of docker.io/alpine/helm:3.22.2> \
  --platform-settings read --out result.txt
```

1. It lists the namespaces that have orders. One that was not given stops the run before anything is made: the file
   names it. `--partial` goes on without it, and still says so.
2. It makes the bundle of the release's charts and a run id, and reads the API server's addresses.
3. It creates a namespace for this run, `check-orders-render-<run id>`, and the objects below. The API server checks each
   of them first (`kubectl create --dry-run=server`). A namespace of that name that exists stops the run, and so does an
   object of something else in the new one (see "The two looks into the run's namespace").
4. It waits for the result (`wait.sh`). The result's first line must name this run, the version and the bundle's sha256,
   so nothing of an earlier run or another release can be read as this one's. Before the result is taken into the file of
   `--out`, it looks into the run's namespace again.
5. It deletes everything it made, whatever happened: after an error, Ctrl-C, a hang-up or SIGTERM too. Then it reads by
   label that nothing is left; if it cannot tell, or something is left, it says so and ends with exit 2.

Only `kill -9` or a lost machine leaves the objects behind. This finds them:
`kubectl get namespaces,roles,rolebindings -A -l app.kubernetes.io/name=check-orders-render`.

**The result names namespaces and orders.** It goes to the file of `--out` (a new file, mode 600) and nowhere else: not
to the Job's log, which a cluster may collect, not to an Event, not to the terminal, which gets counts. Step 1 asks the
API server for a table of names; the orders' specs are not in it, but their metadata is, and with it any annotation in
which `kubectl apply` stored the order.

## The two looks into the run's namespace

The wrapper lists what is in the run's namespace twice: right after it creates the namespace, and after the result has
arrived, before it writes it to `--out`. This is two looks, not constant watching.

- It lists ServiceAccounts, Secrets, ConfigMaps, Services, PersistentVolumeClaims, Pods, Deployments, StatefulSets,
  DaemonSets, ReplicaSets, Jobs, CronJobs, Roles, RoleBindings, NetworkPolicies and, where the cluster has Cilium's
  CRDs, CiliumNetworkPolicies.
- Allowed are the `default` ServiceAccount and the ConfigMap `kube-root-ca.crt`, which Kubernetes makes itself, and at
  the second look the run's own objects by name and the Job's pod by the Job's uid. Events are not listed.
- Anything else, or a look that cannot be made, means `not measured`: the result is not taken, everything the run made is
  deleted and the exit is 2. A cluster that puts its own objects into every new namespace stops the run too.

Not seen: an object that is added and removed between the two looks, or added after the second; a change to one of the
run's own objects; other kinds of object; and anything outside the namespace, such as a ClusterRoleBinding or a
cluster-wide network policy.

## What it creates

The Job reads the orders through the API server and renders them in a memory-backed `emptyDir`. The result stays there
until `wait.sh` reads it with `kubectl exec`. The charts come in ConfigMaps: the bundle is split into parts of at most
700 KiB, about two for one release. The Job pulls no chart; the cluster pulls its two images.

- the namespace. Its ServiceAccount may list the orders of every namespace given, and whoever may create pods or tokens
  in a namespace can use its ServiceAccounts. In a new namespace only the cluster's administrators can;
- the ServiceAccount;
- in each orders namespace, a Role with `list` on `openstacks.composition.krateo.io` only, and a RoleBinding;
- with `--platform-settings read`, also `get` on that one ConfigMap, by name;
- a NetworkPolicy with no ingress and egress only to the API server's addresses. It restricts traffic only where the
  cluster enforces network policies;
- where the cluster has Cilium's CRDs, a CiliumNetworkPolicy with egress to the entity `kube-apiserver` at the same
  ports: Cilium does not match an address of one of the cluster's own nodes against an `ipBlock`. Measured on kind with
  Cilium 1.20.5 and kube-proxy replacement: with the NetworkPolicy alone the Job did not reach an API server on one of
  the cluster's nodes and measured nothing; with both policies it did, and its container reached no other address (two
  on the internet, a pod, the DNS service, a node's kubelet), all of which a pod without the policies reached;
- the ConfigMaps;
- the Job. It runs as a non-root user, with a read-only root filesystem, no privilege escalation and every capability
  dropped. It has a deadline and a TTL and never starts a second pod. Both images are pinned by digest; `manifests.py`
  prints nothing until both digests are given. The ServiceAccount's token is not mounted automatically: a projected
  volume brings it to the check's container only, not to the init container.

A Job without a result is `not measured`: its deadline passed, a container could not start, or an image could not be
pulled (docker.io limits pulls without a login). At the first failed pull the Job is deleted, since the cluster would
otherwise go on pulling. Then run it again later, or name a copy of the same image in another registry (`--image`,
`--helm-image`, the same digests).

`alpine/k8s` carries bash, python3 and kubectl; its own helm is another version and is not used. helm v3.22.2 comes from
`alpine/helm:3.22.2`: an init container, with the same security context, copies it into a memory-backed `emptyDir` that
the check mounts read-only and has first on its PATH. Digests and versions are checked on a test machine before use; on
2026-12-31 they were:

| Image | Digest | Carries |
|---|---|---|
| `docker.io/alpine/k8s:1.37.4` | `sha256:cab28545efcaa712d0493994d01040683f625ee4db65aa43c37d8e666a65a887` | kubectl v1.37.4, Python 3.14.11, bash 5.3.9 |
| `docker.io/alpine/helm:3.22.2` | `sha256:2dba0a1e8a094be67eeb5e816998dcf21d7ca3b717382f85a14263824bcc2cca` | helm v3.22.2 |

The orders are read only by this Job: there is no mode that takes them to another machine. For a test, make orders up on
a kind cluster and give `--chart-dir <checkout>` for the charts of a checkout.

`hack/validate-check-orders-render.py` (gate `validate-check-orders-render`) tests all of it on made-up orders, with one
value planted in a field and one in a key. Neither may appear in what it prints.

## Open limits

To be settled before the check is used on a cluster whose orders matter:

- **The integration descriptor.** The result has no line that says whether an order's blueprint integration descriptor
  is published after the update.
- **The images.** The two third-party images above are pulled from docker.io by digest; there is no copy of them in this
  project's registry. Both run in the Job, and `alpine/k8s` reads all orders.
- **The look for namespaces that were not given.** Step 1 asks for the table of all orders, so the names and the
  metadata of every order reach the machine the wrapper runs on. An annotation in that metadata, such as the one
  `kubectl apply` stores, can hold the full order.
