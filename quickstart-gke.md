# Quickstart (GKE) — OpenStack with compute (Nova/QEMU)

One worked example of a cluster that can run the compute plane: a **disposable GKE cluster** with **Ubuntu** nodes. They are
amd64 and have the Open vSwitch kernel module, which Container-Optimized OS doesn't ship. Nova runs the VMs in **QEMU**
(software virtualization, no KVM). Any other cluster with such nodes works the same way.

This page holds only what is special about GKE. The installation itself is the one in [README.md, Install](README.md#install).

## 1. The cluster

```sh
gcloud container clusters create osh --zone us-central1-a --num-nodes 3 \
  --machine-type n2-standard-16 --image-type UBUNTU_CONTAINERD \
  --disk-type pd-standard --disk-size 100 --no-enable-autoupgrade --no-enable-autorepair
gcloud container clusters get-credentials osh --zone us-central1-a
```

Three nodes of this size are what the releases listed in the README were run on with every component. For a few components
(`spec.enabled`), less is enough.

## 2. Install

Follow [README.md, Install](README.md#install) from top to bottom, with two changes:

- **All four node labels**, on every node:

  ```sh
  kubectl label --overwrite nodes --all openstack-control-plane=enabled openstack-compute-node=enabled \
    openvswitch=enabled openstack-network-node=enabled
  ```

- **Your own copy of the example**, with the compute plane and GKE's node MTU. Set `BP_VERSION` as the README does, make the
  copy, and use it as `OS`:

  ```sh
  curl -sfL https://github.com/krateo-blueprints/krateo-openstack-blueprint/releases/download/${BP_VERSION}/example-openstack.yaml \
    | sed 's/profile: identity/profile: full-strict/' > openstack-full.yaml
  # then add to its spec:
  #   network:
  #     underlayMTU: 1460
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

By default Horizon is on NodePort `31000`; `kubectl -n openstack port-forward svc/horizon-int 8080:80` is enough for a quick look.
For an address of its own, let GKE create a load balancer, through the `Openstack` resource:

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

## Teardown (important — this cluster costs money)

Deleting a GKE cluster does **not** delete the persistent disks behind its volume claims, and
StatefulSet claims (MariaDB, RabbitMQ) outlive their release by design. Uninstall first, then
delete the claims, and only then the cluster. Measured on #204: done in this order, every claim
disk was deleted; deleting the cluster alone left three of them behind (#179).

```sh
kubectl -n openstack delete openstacks.composition.krateo.io openstack   # uninstalls every component
helm -n openstack list -a                                                # wait until this is empty
kubectl -n openstack delete pvc --all --wait=true                        # releases the claim disks
kubectl get pv                                                           # wait until this is empty
gcloud container clusters delete osh --zone us-central1-a --quiet
```

Completed hook Jobs stay in the namespace after the uninstall (#206); deleting the cluster removes
them.
