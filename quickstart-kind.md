# Quickstart (kind) — OpenStack identity plane

Deploy the **identity plane** (MariaDB, Memcached, Keystone, Glance, Horizon) on a local [kind](https://kind.sigs.k8s.io/)
cluster. For compute (Nova and VMs) the nodes need the host's `openvswitch` kernel module, which a Mac doesn't have; see
[`quickstart-compute.md`](quickstart-compute.md).

This page holds only what is special about kind. The installation itself is the one in [README.md, Install](README.md#install).

> **Apple Silicon.** The OpenStack images are amd64-only, and some are manifest *lists* without arm64, which an arm64 node
> refuses. `tools/kind-load-images.sh` loads them into the kind node as amd64; they then run under Rosetta or qemu. On an amd64
> machine, skip that step.

## 1. The cluster

```sh
kind create cluster --config tools/kind-openstack.yaml
tools/kind-load-images.sh openstack         # Apple Silicon only
```

## 2. Install

Follow [README.md, Install](README.md#install) from top to bottom, with the published example as it is: it is
`profile: identity`, for which one node label is enough:

```sh
kubectl label --overwrite nodes --all openstack-control-plane=enabled
```

Watch it roll out, each component once the ones it needs are Ready:

```sh
kubectl get compositiondefinitions -n openstack    # the components it registered
kubectl get openstackmariadb,openstackmemcached,openstackkeystone,openstackglance,openstackhorizon -n openstack
kubectl -n openstack rollout status deploy/keystone-api --timeout=600s
```

> **Floating IPs on kind.** kind's own network plugin rewrites the sender of every packet that does not go to a pod, and that
> includes what a VM sends: a floating IP then never answers (measured: 0 of 5 pings, with the rule below 5 of 5). It concerns
> only clusters that run Nova. Set it on every node, and again after a node restarts:
>
> ```sh
> sudo modprobe xt_physdev     # on the host
> for n in $(kind get nodes --name openstack); do
>   docker exec "$n" iptables -t nat -I POSTROUTING 1 -m physdev --physdev-is-bridged -j RETURN
> done
> ```

## 3. Verify

```sh
# The admin openrc is the keystone-keystone-admin Secret, generated per install (#228); envFrom
# reads it without writing the password into the Pod object.
kubectl -n openstack run osclient --rm -it --restart=Never \
  --image=quay.io/airshipit/openstack-client:2025.1-ubuntu_jammy \
  --overrides='{"spec":{"containers":[{"name":"osclient","image":"quay.io/airshipit/openstack-client:2025.1-ubuntu_jammy","stdin":true,"tty":true,"command":["openstack","token","issue"],"envFrom":[{"secretRef":{"name":"keystone-keystone-admin"}}]}]}}'
```

A token table means identity is functional.

## 4. The dashboard (Horizon)

Open Horizon with `kubectl -n openstack port-forward svc/horizon-int 8080:80` and visit `http://localhost:8080`. (To use the kind
`extraPortMappings` in `tools/kind-openstack.yaml` instead, set `componentValues.horizon.network.dashboard.service.type: NodePort`
and visit `http://localhost:31000`.) Log in as `admin`, domain `Default`, with the install's generated password, `kubectl -n openstack get secret openstack-credential-identity-admin -o jsonpath='{.data.password}' | base64 -d`:

| Login | Identity → Projects (logged in as admin) |
| ----- | ---------------------------------------- |
| ![Horizon login](docs/horizon-login.png) | ![Horizon dashboard](docs/horizon-dashboard.png) |

The Identity panels are populated by Keystone. (The default *Compute* panel shows "not authorized"
on the identity profile — Nova is part of the compute plane; see [`quickstart-compute.md`](quickstart-compute.md).)

## Teardown

```sh
kind delete cluster --name openstack
```
