# Quickstart (compute) — OpenStack that runs VMs

For a cluster that can run Nova and Neutron, from any provider or on your own machines. Nova runs the VMs in **QEMU** (software
virtualization) unless the nodes have `/dev/kvm`; see
[README.md](README.md#running-guests-on-kvm) for that.

This page holds only what the compute plane needs on top. The installation itself is the one in
[README.md, Install](README.md#install).

## 1. The cluster

| Needed | Why |
|---|---|
| amd64 nodes | the OpenStack images are amd64-only |
| the `openvswitch` kernel module on the nodes | Neutron's network runs on it. Ubuntu nodes have it; small, container-only node images often don't |
| privileged pods and host networking allowed | libvirt, Open vSwitch and the Neutron agents need them |
| a default StorageClass | for the volumes of MariaDB and RabbitMQ |
| for every component: 3 nodes with 16 vCPUs and 64 GB each | the size most releases listed in the README were run on; less is enough for a few components (`spec.enabled`) |

Check the module on a node:

```sh
modprobe openvswitch && lsmod | grep openvswitch
```

Run with every component on Ubuntu nodes of a managed cluster (up to 0.3.76), and on kind on one amd64 Ubuntu machine (0.3.82).
On kind, floating IPs need [one more rule](quickstart-kind.md).

## 2. Install

Follow [README.md, Install](README.md#install) from top to bottom, with two changes:

- **All four node labels**, on every node:

  ```sh
  kubectl label --overwrite nodes --all openstack-control-plane=enabled openstack-compute-node=enabled \
    openvswitch=enabled openstack-network-node=enabled
  ```

- **Your own copy of the example**, with the compute plane and the annotation that
  [approves the compute tier](README.md#the-compute-tier-needs-an-approval) (apply it as a user who holds that right). Set `BP_VERSION` as the README does, make the copy, and use it as `OS`:

  ```sh
  curl -sfL https://github.com/krateo-blueprints/krateo-openstack-blueprint/releases/download/${BP_VERSION}/example-openstack.yaml \
    | sed 's/profile: identity/profile: full-strict/' \
    | awk '{print} /^metadata:$/ {print "  annotations:"; print "    openstack.krateo.io/compute-approved: \"yes\""}' \
    > openstack-full.yaml
  # only if the nodes' network has an MTU below 1500 (`ip link` on a node), add to its spec:
  #   network:
  #     underlayMTU: <the nodes' MTU>
  OS=openstack-full.yaml
  ```

## 3. Verify

Identity (works natively, no emulation):

```sh
# The admin openrc is the keystone-keystone-admin Secret, generated per install (#228); envFrom
# reads it without writing the password into the Pod object.
kubectl -n openstack run osclient --restart=Never --image=quay.io/airshipit/openstack-client:2025.1-ubuntu_jammy \
  --overrides='{"spec":{"containers":[{"name":"osclient","image":"quay.io/airshipit/openstack-client:2025.1-ubuntu_jammy","stdin":true,"tty":true,"command":["sleep","1d"],"envFrom":[{"secretRef":{"name":"keystone-keystone-admin"}}]}]}}'
kubectl exec -n openstack osclient -- openstack token issue
```

Compute:

```sh
kubectl exec -n openstack osclient -- openstack --os-interface internal compute service list
kubectl exec -n openstack osclient -- openstack --os-interface internal hypervisor list
kubectl exec -n openstack osclient -- openstack --os-interface internal network agent list
```

libvirt reports the domain type `qemu` (software virtualization), and the OVS agent brings up `br-int` and `br-tun`.

## 4. The dashboard (Horizon)

Log in as `admin`, domain `Default`, with the install's generated password:

```sh
kubectl -n openstack get secret openstack-credential-identity-admin -o jsonpath='{.data.password}' | base64 -d
```

By default Horizon is reachable from inside the cluster only; `kubectl -n openstack port-forward svc/horizon-int 8080:80` is enough for a quick look.
For an address of its own, on a cluster that can create load balancers, use the `Openstack` resource:

```sh
kubectl -n openstack patch openstacks.composition.krateo.io openstack --type merge -p '
spec:
  componentValues:
    horizon:
      network:
        dashboard:
          service:
            type: LoadBalancer
'
kubectl -n openstack get svc horizon-int -w      # wait for the external IP, then open http://<EXTERNAL-IP>
```

![Horizon over the LoadBalancer public IP](docs/horizon-loadbalancer.png)

## Teardown

Uninstall first, then delete the volume claims, and only then the cluster. Many providers keep the disks behind the claims, and
bill them, when only the cluster is deleted.

```sh
kubectl -n openstack delete openstacks.composition.krateo.io openstack   # uninstalls every component
helm -n openstack list -a                                                # wait until this is empty
kubectl -n openstack delete pvc --all --wait=true                        # releases the claim disks
kubectl get pv                                                           # wait until this is empty
```

Then delete the cluster. Completed hook Jobs stay in the namespace after the uninstall (#206); deleting the cluster removes them.
