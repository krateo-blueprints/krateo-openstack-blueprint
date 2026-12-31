#!/usr/bin/env python3
"""The Kubernetes objects of one run of the check, printed as one JSON List for `kubectl create -f` (not apply: apply
stores each object in an annotation, which a 700 KiB part does not fit). ../check-orders-render.sh creates them, waits
and deletes them; README.md beside this file says how to run it and read the result. Standard library only.

  manifests.py --run-id <8 to 16 of a-z0-9> --version <the charts' version> --bundle <file.tgz from bundle.sh> \\
               --orders-namespace <ns> [--orders-namespace <ns>...] \\
               --image-digest sha256:<64 hex> --helm-image-digest sha256:<64 hex> \\
               --api-server <ip or cidr>:<port> [--api-server ...] [--cilium] [--platform-settings read|skip]
  manifests.py --run-id <id> --print-namespace        (the run's namespace alone, which must exist before the rest)

Every object is named check-orders-render-<run id>, and the Job lives in a namespace of that name made for this run:
nobody but the cluster's administrators has a right there, so nobody else can use the Job's ServiceAccount, which may
list the orders of every namespace given. Nothing of an earlier run has these names. The Job is given the bundle's
sha256 and the charts' version, compares both with what it mounts, and repeats them in the result.

The orders never leave the cluster and are never written to a disk: the Job reads them through the API server, renders
in a memory-backed emptyDir, and keeps the result there until wait.sh fetches it. It needs no registry: the charts
come in ConfigMaps (the bundle, split into parts of at most 700 KiB), the scripts in one more.

What it prints, all labelled app.kubernetes.io/name=check-orders-render and app.kubernetes.io/instance=<name>:
  - a ServiceAccount;
  - in each --orders-namespace a Role with list on openstacks.composition.krateo.io only, and a RoleBinding to that
    ServiceAccount; with --platform-settings read, also get on the one ConfigMap of the platform's allowed fields
    (krateo-system/openstack-platform-limits), by name;
  - a NetworkPolicy: no ingress; egress only to the API server's addresses (--api-server, the endpoints of the
    `kubernetes` Service). It restricts traffic only where the cluster enforces network policies;
  - with --cilium, a CiliumNetworkPolicy with egress to the entity kube-apiserver at the same ports: Cilium does not
    match an address of one of the cluster's own nodes against an ipBlock;
  - the ConfigMaps of the scripts and the bundle;
  - the Job: non-root, read-only root filesystem, no privilege escalation, every capability dropped, no service
    links, no automatic token (a projected one is mounted in the check's container only), activeDeadlineSeconds and
    ttlSecondsAfterFinished set, backoffLimit 0. An init container with the same security context copies
    core-provider's helm into a second memory-backed emptyDir, which the check mounts read-only and finds first on its
    PATH.
The images are docker.io/alpine/k8s:1.37.4 (bash, python3, kubectl) and docker.io/alpine/helm:3.22.2 (helm), both by
digest. There is no default digest: the objects are not printed until both are given.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = {
    "job.sh": os.path.join(HERE, "job.sh"),
    "check_orders_render.py": os.path.join(HERE, "check_orders_render.py"),
}
PART = 700 * 1024
BASE = "check-orders-render"
# The init container's helm first, then the image's own PATH.
PATH = "/helm:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
DNS1123 = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


def fail(msg):
    sys.stderr.write("manifests.py: %s\n" % msg)
    sys.exit(2)


def api_server(v):
    m = re.match(r"^([0-9a-fA-F:.]+)(/[0-9]{1,3})?:([0-9]{1,5})$", v) or re.match(
        r"^\[([0-9a-fA-F:]+)\](/[0-9]{1,3})?:([0-9]{1,5})$", v)
    if not m:
        fail("--api-server %s is not <ip or cidr>:<port>" % v)
    ip, bits, port = m.group(1), m.group(2), int(m.group(3))
    return {"cidr": ip + (bits or ("/128" if ":" in ip else "/32")), "port": port}


def chart_versions(path):
    """{chart: version} of the bundle's charts, helm-toolkit apart (a library: it is no chart of the release)."""
    out = {}
    try:
        with tarfile.open(path) as t:
            for m in t.getmembers():
                c = re.match(r"^(?:\./)?([A-Za-z0-9_.-]+)/Chart\.yaml$", m.name)
                if c and c.group(1) != "helm-toolkit" and m.isfile():
                    v = re.search(r"^version:\s*['\"]?([^'\"\s]+)", t.extractfile(m).read().decode(), re.M)
                    out[c.group(1)] = v.group(1) if v else "unknown"
    except (OSError, tarfile.TarError):
        fail("the bundle cannot be read")
    return out


def main(argv):
    p = argparse.ArgumentParser(description="the objects of one run of check-orders-render")
    p.add_argument("--run-id", required=True)
    p.add_argument("--print-namespace", action="store_true")
    p.add_argument("--version", help="the version every chart of the bundle has")
    p.add_argument("--orders-namespace", action="append", default=[])
    p.add_argument("--image", default="docker.io/alpine/k8s:1.37.4")
    p.add_argument("--image-digest")
    p.add_argument("--helm-image", default="docker.io/alpine/helm:3.22.2")
    p.add_argument("--helm-image-digest")
    p.add_argument("--api-server", action="append", default=[])
    p.add_argument("--cilium", action="store_true")
    p.add_argument("--bundle")
    p.add_argument("--platform-settings", choices=("read", "skip"), default="skip")
    p.add_argument("--settings-namespace", default="krateo-system")
    p.add_argument("--settings-name", default="openstack-platform-limits")
    p.add_argument("--allow-empty", action="store_true")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--deadline-seconds", type=int, default=3600)
    p.add_argument("--ttl-seconds", type=int, default=3600)
    p.add_argument("--memory", default="1536Mi", help="the container's memory limit (the emptyDir counts against it)")
    p.add_argument("--work-size", default="768Mi", help="the emptyDir's sizeLimit")
    p.add_argument("--cpu", default="1")
    a = p.parse_args(argv)
    if not re.match(r"^[a-z0-9]{8,16}$", a.run_id):
        fail("--run-id must be 8 to 16 of a-z0-9")
    name = "%s-%s" % (BASE, a.run_id)
    labels = {"app.kubernetes.io/name": BASE, "app.kubernetes.io/instance": name,
              "app.kubernetes.io/part-of": "krateo-openstack-blueprint"}
    if a.print_namespace:
        json.dump({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name, "labels": dict(
            labels, **{"pod-security.kubernetes.io/enforce": "restricted"})}}, sys.stdout, indent=1)
        sys.stdout.write("\n")
        return 0
    for opt, v in (("--version", a.version), ("--orders-namespace", a.orders_namespace), ("--bundle", a.bundle),
                   ("--api-server", a.api_server)):
        if not v:
            fail("%s is required" % opt)
    for opt, digest, image in (("--image-digest", a.image_digest, a.image),
                               ("--helm-image-digest", a.helm_image_digest, a.helm_image)):
        if not re.match(r"^sha256:[0-9a-f]{64}$", digest or ""):
            fail("%s must be sha256:<64 hex>, the digest of %s as checked on a test machine" % (opt, image))
    for n in [a.settings_namespace, a.settings_name] + a.orders_namespace:
        if not DNS1123.match(n):
            fail("%s is not a name a namespace or an object can have" % n)
    if name in a.orders_namespace:
        fail("the run's own namespace cannot be an --orders-namespace")
    if len(set(a.orders_namespace)) != len(a.orders_namespace):
        fail("an --orders-namespace is given twice")
    if not (60 <= a.deadline_seconds <= 86400 and 60 <= a.ttl_seconds <= 30 * 86400 and 1 <= a.jobs <= 16):
        fail("--deadline-seconds, --ttl-seconds or --jobs is out of range")
    apis = [api_server(v) for v in a.api_server]
    blob = open(a.bundle, "rb").read()
    parts = [blob[i:i + PART] for i in range(0, len(blob), PART)]
    if not parts or len(parts) > 40:
        fail("the bundle is empty or larger than 40 parts")
    versions = chart_versions(a.bundle)
    other = sorted(c for c, v in versions.items() if v != a.version)
    if not versions or other:
        fail("the bundle is not of version %s: %s" % (a.version, ", ".join(
            "%s is %s" % (c, versions[c]) for c in other[:5]) or "it holds no chart"))
    sha = hashlib.sha256(blob).hexdigest()

    def meta(name, ns):
        return {"name": name, "namespace": ns, "labels": dict(labels)}

    objs = [{"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta(name, name),
             "automountServiceAccountToken": False}]
    subject = [{"kind": "ServiceAccount", "name": name, "namespace": name}]
    for ns in a.orders_namespace:
        objs.append({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": meta(name, ns),
                     "rules": [{"apiGroups": ["composition.krateo.io"], "resources": ["openstacks"],
                                "verbs": ["list"]}]})
        objs.append({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding", "metadata": meta(name, ns),
                     "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": name},
                     "subjects": subject})
    if a.platform_settings == "read":
        rn = name + "-platform-settings"
        objs.append({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role",
                     "metadata": meta(rn, a.settings_namespace),
                     "rules": [{"apiGroups": [""], "resources": ["configmaps"], "resourceNames": [a.settings_name],
                                "verbs": ["get"]}]})
        objs.append({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
                     "metadata": meta(rn, a.settings_namespace),
                     "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": rn},
                     "subjects": subject})
    objs.append({"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": meta(name, name),
                 "spec": {"podSelector": {"matchLabels": dict(labels)}, "policyTypes": ["Ingress", "Egress"],
                          "ingress": [],
                          "egress": [{"to": [{"ipBlock": {"cidr": x["cidr"]}}],
                                      "ports": [{"protocol": "TCP", "port": x["port"]}]} for x in apis]}})
    if a.cilium:
        objs.append({"apiVersion": "cilium.io/v2", "kind": "CiliumNetworkPolicy", "metadata": meta(name, name),
                     "spec": {"endpointSelector": {"matchLabels": dict(labels)},
                              "egress": [{"toEntities": ["kube-apiserver"], "toPorts": [{"ports": [
                                  {"port": str(x), "protocol": "TCP"} for x in sorted({y["port"] for y in apis})]}]}]}})
    objs.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta(name + "-scripts", name),
                 "data": {k: open(v).read() for k, v in SCRIPTS.items()}})
    objs.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta(name + "-bundle-index", name),
                 "data": {"sha256": sha, "parts": str(len(parts))}})
    for i, b in enumerate(parts):
        objs.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("%s-bundle-%03d" % (name, i),
                                                                               name),
                     "binaryData": {"part": base64.b64encode(b).decode()}})

    volumes = [{"name": "work", "emptyDir": {"medium": "Memory", "sizeLimit": a.work_size}},
               {"name": "helm", "emptyDir": {"medium": "Memory", "sizeLimit": "128Mi"}},
               # What automountServiceAccountToken would mount, but in the check's container only: the init container
               # reads nothing from the API server. The token outlives the Job's deadline.
               {"name": "token", "projected": {"defaultMode": 0o444, "sources": [
                   {"serviceAccountToken": {"path": "token", "expirationSeconds": a.deadline_seconds + 3600}},
                   {"configMap": {"name": "kube-root-ca.crt", "items": [{"key": "ca.crt", "path": "ca.crt"}]}},
                   {"downwardAPI": {"items": [{"path": "namespace",
                                               "fieldRef": {"apiVersion": "v1", "fieldPath": "metadata.namespace"}}]}},
               ]}},
               {"name": "scripts", "configMap": {"name": name + "-scripts", "defaultMode": 0o555}},
               {"name": "bundle-index", "configMap": {"name": name + "-bundle-index"}}]
    mounts = [{"name": "work", "mountPath": "/work"},
              {"name": "helm", "mountPath": "/helm", "readOnly": True},
              {"name": "token", "mountPath": "/var/run/secrets/kubernetes.io/serviceaccount", "readOnly": True},
              {"name": "scripts", "mountPath": "/scripts", "readOnly": True},
              {"name": "bundle-index", "mountPath": "/bundle/index", "readOnly": True}]
    for i in range(len(parts)):
        volumes.append({"name": "bundle-%03d" % i, "configMap": {"name": "%s-bundle-%03d" % (name, i)}})
        mounts.append({"name": "bundle-%03d" % i, "mountPath": "/bundle/%03d" % i, "readOnly": True})
    args = ["--run-id", a.run_id, "--bundle-parts", "/bundle", "--expect-bundle-sha256", sha,
            "--expect-version", a.version, "--platform-settings", a.platform_settings, "--jobs", str(a.jobs)]
    args += ["--allow-empty"] if a.allow_empty else []
    for ns in a.orders_namespace:
        args += ["--namespace", ns]
    security = {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False, "runAsNonRoot": True,
                "capabilities": {"drop": ["ALL"]}}
    objs.append({
        "apiVersion": "batch/v1", "kind": "Job", "metadata": meta(name, name),
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": a.deadline_seconds,
            "ttlSecondsAfterFinished": a.ttl_seconds,
            "template": {
                "metadata": {"labels": dict(labels)},
                "spec": {
                    "serviceAccountName": name,
                    "automountServiceAccountToken": False,
                    "restartPolicy": "Never",
                    "terminationGracePeriodSeconds": 5,
                    "enableServiceLinks": False,
                    "securityContext": {"runAsNonRoot": True, "runAsUser": 65534, "runAsGroup": 65534,
                                        "seccompProfile": {"type": "RuntimeDefault"}},
                    "initContainers": [{
                        "name": "helm",
                        "image": "%s@%s" % (a.helm_image, a.helm_image_digest),
                        "imagePullPolicy": "IfNotPresent",
                        "command": ["sh", "-c", 'cp "$(command -v helm)" /helm/helm && chmod 0555 /helm/helm'],
                        "resources": {"requests": {"cpu": "50m", "memory": "128Mi"},
                                      "limits": {"cpu": a.cpu, "memory": "256Mi"}},
                        "securityContext": dict(security),
                        "volumeMounts": [{"name": "helm", "mountPath": "/helm"}],
                    }],
                    "containers": [{
                        "name": "check",
                        "image": "%s@%s" % (a.image, a.image_digest),
                        "imagePullPolicy": "IfNotPresent",
                        "command": ["bash", "/scripts/job.sh"],
                        "args": args,
                        "env": [{"name": "CHECK_ORDERS_WORKDIR", "value": "/work"}, {"name": "PATH", "value": PATH}],
                        "resources": {"requests": {"cpu": "250m", "memory": "512Mi"},
                                      "limits": {"cpu": a.cpu, "memory": a.memory}},
                        "securityContext": dict(security),
                        "volumeMounts": mounts,
                    }],
                    "volumes": volumes,
                },
            },
        },
    })
    json.dump({"apiVersion": "v1", "kind": "List", "items": objs}, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
