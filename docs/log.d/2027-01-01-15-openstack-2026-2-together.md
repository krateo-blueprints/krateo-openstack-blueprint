---
type: Log
title: OpenStack 2026.2 in one release, and what to know before ordering it
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** every OpenStack chart runs OpenStack 2026.2 and stands on openstack-helm `b664a483f`, with the umbrella's own version set to
  2026.2. The entries before this one describe each service.
- **New installations only.** An update from 0.3.x has not been tried and is not claimed. Never point this release at an existing
  Nova database of 0.3.x.
- **An order that has to be changed by hand:** Nova's `endpoints.oslo_db` is the API database now, and its main database is
  `endpoints.oslo_db_cell1`. The old `endpoints.oslo_db_api` is refused.
- **When a node dies, Kubernetes does not replace the pods of a StatefulSet by itself.** That now concerns `cinder-volume`,
  `manila-share` and the other Manila services, Nova's scheduler and conductor, `heat-engine`, Neutron's RPC server, CloudKitty's
  processor, Watcher's applier, Masakari's engine, and the conductors of Cyborg, Ironic and Tacker. Running machines go on. Make
  sure that the node is really off, then run
  `kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute`, or delete the node if it never comes
  back. The entry for Cinder and Manila has the steps and what must never be done there.
- **Freezer:** whoever has the `reader` role in a project sees all its backups and jobs, and every `member` can change or delete
  them. No setting brings the view per person back; use separate projects.
- **Neutron:** networks move away from a DHCP agent that has not reported for 150 seconds. Routers do not move by themselves.
- **CloudKitty:** network traffic has no price. When a volume is handed to another project, its last one or two hours with the
  first owner are billed to nobody.
- **Horizon** applies OpenStack's new default roles, and uses the project's token on the Identity pages. This concerns people who
  manage a domain and are not cloud administrators.
- **Magnum is not part of this release.** The 2026.2 image has no cluster driver, so Magnum cannot create a cluster. No profile
  selects it, an order that lists it in `enabled` is refused with that reason, and its chart is not published. It returns once it has
  created a cluster in a test. The chart's work for 2026.2 stays in the repository and is checked by the gates.
- **Blazar is not part of this release** either: its reservations are not enforced with the Nova image in use, and the end of a
  host reservation deletes the servers on the reserved host.
- **A TLS switch encrypts the connection or is refused.** In Blazar, Freezer, Tacker, Trove and Zaqar `tls.oslo_db` mounted the
  certificate and left the database connection without TLS; now the address carries the TLS options, as in the others. CloudKitty refuses
  the switch. `tls.oslo_messaging` is refused where the service sends no messages or its chart has no such setting, and elsewhere unless the message library's own
  `ssl` option is on. The refusal names every value that is missing. TLS to MariaDB or RabbitMQ has not been tested on a cluster.
- **Backups made with the shared script** end with an error when a step fails (before, the Job looked successful), and an archive gets its
  name only when it is complete.
- **The test pod** (`manifests.pod_rally_test`, off by default) is refused without a password of its own for its Keystone user. The
  umbrella passes one.
- **With `publicEndpoints`** Horizon answers only its public name, its Service's name and `localhost`. Skyline still has no public
  address.
- **With OVN** `nova-compute` reaches Open vSwitch's database by its socket. It used a port that only the Open vSwitch agent opens, so a
  machine got no network. Not tested on a cluster yet.
- **Ironic's console proxy** (off by default) runs twice, with a disruption budget. The conductor and `manila-share` run on the
  node's network and no longer have a Service that selects them: it put the node's own address under the Service's name (#200).
- **Passwords only where they are read:** Octavia's driver agent and CloudKitty's storage job no longer get the RabbitMQ password.
  `cinder-volume` restarts again when the administrator's password changes.
- **Gates:**
  - `hack/validate-chart-switches.py`: a form offers only switches that exist and that a template reads; uWSGI's statistics stay on
    127.0.0.1 and every API has more than one thread; with `tls.oslo_db` every database address carries the TLS options.
  - `hack/validate-pod-references.py` also refuses a mount inside a read-only folder, for every chart as the umbrella delivers it.
  - `hack/revendor.py` keeps the licence header of upstream's `values.yaml`; it was missing in 28 charts and is back.
