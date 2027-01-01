---
type: Log
title: Glance, Cinder and Manila follow openstack-helm master and OpenStack 2026.2
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** the three charts are merged with openstack-helm of 30 December 2026 and run the 2026.2 images. Meant for a new install;
  an update of an existing one is not tested.
- **To know when you order:**
  - `cinder-volume`, `manila-data`, `manila-scheduler` and `manila-share` are StatefulSets. The switches `manifests.deployment_volume`,
    `deployment_data`, `deployment_scheduler` and `deployment_share` are refused; use `manifests.statefulset_...`. The host names
    `cinder-volume-worker` and `manila-share-worker` stay.
  - Glance and Cinder refuse `manifests.certificates`: `tls.oslo_db` and `tls.oslo_messaging` switch TLS on per connection, with the
    client certificate in the Secret `secrets.tls.client.<service>`.
  - The Ingress objects and the image sync are gone. Use `publicEndpoints`.
  - Both TLS switches also need a cert-manager issuer for the client certificate, in
    `endpoints.oslo_db.host_fqdn_override.default.tls.issuerRef` (`name` and `kind`), even if only `tls.oslo_messaging` is on.
    `tls.oslo_messaging` needs `endpoints.oslo_messaging.port.https.default` too. The three charts now name what is missing.
    `tls.oslo_messaging` by itself only mounts the certificate, so it is refused without `ssl: true` under
    `conf.<service>.oslo_messaging_rabbit`. Set the `ssl_ca_file`, `ssl_cert_file` and `ssl_key_file` there too, and the TLS port
    in `endpoints.oslo_messaging.port.amqp.default`.
  - With Manila `tls.oslo_db` now puts the TLS options into the database URL: before, the certificate was mounted and the
    connection stayed without TLS. TLS is not tested on a cluster.
  - Manila's test pod (`manifests.pod_rally_test`, off by default) needs `endpoints.identity.auth.test.passwordFrom`: its user has
    the role `admin` and would get the published default password.
  - Each `manila-share` backend can have its own StatefulSet: `pod.split_share_backends`.
- **Who may do what in Cinder:** OpenStack 2026.2 uses the new default roles. Creating, changing and attaching volumes needs the role
  `member` in the project, looking at them needs `reader`; an administrator may do both. A user who has only a role of your own
  gets a 403: add `member` or `reader`, or write your rule in `conf.policy`.
- **One `cinder-volume`, one `manila-share`:** `pod.replicas.volume` and `pod.replicas.share` above 1 are refused. All pods have the
  same fixed host name, so two would change the same volumes or shares at the same time. Before, the form allowed up to 5.
  `pod.replicas.backup` above 1 is refused too: a `cinder-backup` that starts marks the unfinished backups and restores of its
  host name as failed, also those another pod is working on (read in the source).
- **When a node dies:** Kubernetes does not replace the pod of a StatefulSet by itself, because it cannot know whether the old one
  still runs. Machines keep their disks and mounted shares; new volumes, attachments, snapshots and shares wait. Two
  `cinder-volume` or two `manila-share` pods with the same host name must never run at the same time: both would change the same
  volumes. So, in this order:
  1. Make sure that the node is off: power it off, or see in the provider's console that it is. "Not reachable" is not enough.
  2. `kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute`. Kubernetes then starts the pods on
     another node. If the node never comes back, `kubectl delete node <node>` does the same.
  3. When the node is back, remove the taint: the same command with a `-` at the end.

  These steps follow Kubernetes' documentation; they have not been tried here on a node that failed.

  Never use `kubectl delete pod --force` while the node may still run.
- **`cinder-backup` is replaced, not rolled:** at an update the old pod ends before the new one starts. Both have the same host
  name, and a starting `cinder-backup` resets the unfinished work of its host.
- **After a restart of `cinder-volume`:** a volume or snapshot that was just being made can end in `error`, and an attachment can
  stay unfinished. Delete the new volume or snapshot that says `error` and ask again. Do not delete a volume that stays
  `reserved` or `attaching`, it holds data. An administrator first checks that no machine uses it: `openstack volume show <volume>`
  lists no attachment, and `openstack server show` of no machine lists the volume. Only then
  `openstack volume set --state available <volume>`. Without this check a second machine could write to the same volume.
- **Cinder's root helper** starts with the one configuration file that the image's filter allows. Read in the source: with
  more files it is refused, and a volume from a qcow2 image fails. The filter and the root rights are unchanged.
- **Against upstream:** liveness of `cinder-api` is a script: an API whose threads all wait for `cinder-volume` is busy, not dead,
  as long as requests still end. It is restarted when none has ended for three RPC timeouts (180 s). uwsgi's statistics port alone,
  which upstream asks, answers even with every worker stuck. The statistics listen on the loopback address. The APIs of Cinder and
  Manila have 4 threads, so one slow request does not hold up the rest. Upstream's waits for `User` and `Endpoint` objects of its own identity controller are left out, because that controller
  is not part of this blueprint.
- **As before:** Cinder needs a storage backend and Manila a share backend; without one the chart refuses to render and says what to set.
  `manila-share` mounts the node's `/run/openvswitch`: on nodes without Open vSwitch set `network.share.openvswitch: false`, which
  CephFS does not need. After a change of Manila's Ceph key, restart `manila-share` yourself.
