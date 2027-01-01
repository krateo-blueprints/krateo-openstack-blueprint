#!/usr/bin/env python3
"""A pod that reads a ConfigMap or Secret of its own chart restarts when that object changes.

    python3 hack/validate-restart-hashes.py [root]

The kubelet does not restart a pod when a mounted ConfigMap or Secret changes, and a subPath mount or an environment
variable never changes at all. What restarts it is a pod annotation that hashes the object's template. A re-import of a
chart from OpenStack-Helm can drop or misname that annotation without any other sign: the render stays valid, the install
works, and only a later upgrade leaves pods on the old configuration.

Comparing annotation names with the previous release does not answer this: the names follow the template files (a chart
whose configuration moved from configmap-etc.yaml to secret-etc.yaml renames its annotation). So the gate asks the
question of the render itself. Every component chart is rendered with every Deployment, StatefulSet and DaemonSet switched
on, with the hash helpers of a staged copy replaced by ones that return the NAME of the file they hash. Then, for each
pod template and each ConfigMap or Secret it reads (a mounted volume, env or envFrom) that the chart itself renders:

- the object comes from another template file: an annotation must hash that file;
- the object comes from the workload's own file (helm-toolkit's daemonset_overrides writes one per DaemonSet): an
  annotation it computes must hold a sha256 (secret-etc-hash for a Secret, configmap-bin-hash for a ConfigMap).

An ExternalSecret counts as the Secret it writes. Objects the chart does not render (a Ceph keyring, the Fernet keys,
which keystone reads again by itself) are outside this gate.

Planted faults: keystone-api without its secret-etc annotation, and helm-toolkit without the line that sets a DaemonSet's
hash, must both be reported. Requires helm and PyYAML. A chart that does not render fails the gate.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
sys.path.insert(0, os.path.join(ROOT, "hack"))
import gate_values  # noqa: E402

# (chart, kind, object name) that a pod reads and need not restart for, each with its reason. An entry nothing meets fails.
NO_RESTART = {
    ("octavia", "Secret", "octavia-keystone-admin"):
        "an init container signs in once to look up the port of its node; what it writes does not depend on the password",
    ("mariadb", "Secret", "mariadb-secrets"):
        "the root login of the server's probes and scripts: MariaDB takes that password when its data directory is created and "
        "keeps it, so a restart with another value would not apply it",
}
# Charts whose pods read no ConfigMap or Secret of their own chart. Every other chart must show at least one, or the render was
# not what this gate thinks it is.
READS_NOTHING = {"redis"}
WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet")
HEX = re.compile(r"^[0-9a-f]{64}$")
MARK = "HASHOF:"
NAMED = '{{- define "%s" -}}{{- printf "HASHOF:%%s" (index . 0) | quote -}}{{- end -}}\n'


def stage(name, tmp, fault=None):
    """A copy of the chart whose hash helpers say which file they hash. fault: (file, regex) of lines to take out."""
    work = os.path.join(tmp, name)
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "blueprints", name, "chart"), work)
    chart_yaml = os.path.join(work, "Chart.yaml")
    text = open(chart_yaml).read()
    open(chart_yaml, "w").write(text.replace("CHART_VERSION", "0.0.0-gate"))
    if "helm-toolkit" in text:
        toolkit = os.path.join(work, "charts", "helm-toolkit")
        shutil.rmtree(toolkit, ignore_errors=True)
        shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), toolkit)
        for helper, f in (("helm-toolkit.utils.hash", "_hash.tpl"), ("helm-toolkit.utils.secret_data_hash", "_secret_data_hash.tpl")):
            path = os.path.join(toolkit, "templates", "utils", f)
            if not os.path.isfile(path):
                raise SystemExit("FAILED MEASUREMENT: helm-toolkit has no utils/%s to stand in for" % f)
            open(path, "w").write(NAMED % helper)
    own = os.path.join(work, "templates", "_bin_hash.tpl")
    if os.path.isfile(own):  # mariadb hashes the keys of configmap-bin.yaml that a pod mounts
        before = open(own).read()
        after = before.replace("{{- $picked | toJson | sha256sum | quote -}}", '{{- "HASHOF:configmap-bin.yaml" | quote -}}')
        if after == before:
            raise SystemExit("FAILED MEASUREMENT: %s has a _bin_hash.tpl this gate does not know" % name)
        open(own, "w").write(after)
    if fault:
        path, pattern = os.path.join(work, fault[0]), fault[1]
        before = open(path).read()
        after = "".join(l for l in before.splitlines(True) if not re.search(pattern, l))
        if after == before:
            raise SystemExit("FAILED MEASUREMENT: the planted fault changes nothing in %s of %s" % (fault[0], name))
        open(path, "w").write(after)
    return work


def render(name, work):
    values = yaml.safe_load(open(os.path.join(work, "values.yaml"))) or {}
    on = {k: True for k in values.get("manifests") or {} if k.startswith(("deployment", "statefulset", "daemonset"))}
    on_file = work + ".on.yaml"
    yaml.safe_dump({"manifests": on}, open(on_file, "w"))
    r = subprocess.run(["helm", "template", name + "-gate", work, "--namespace", "openstack", "--kube-version", "1.36.0",
                        *gate_values.helm_args(work), "-f", on_file], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("FAILED MEASUREMENT: %s does not render with every workload on: %s" % (name, r.stderr.strip()[:400]))
    docs, source = [], ""
    for chunk in re.split(r"(?m)^---[ \t]*$", r.stdout):
        m = re.search(r"(?m)^# Source: \S+/templates/(\S+)", chunk)
        source = m[1] if m else source
        doc = yaml.safe_load(chunk)
        if isinstance(doc, dict) and doc.get("kind"):
            docs.append((source, doc))
    return docs


def reads(pod):
    """(kind, name) of every ConfigMap and Secret a pod reads."""
    out = set()
    containers = (pod.get("containers") or []) + (pod.get("initContainers") or [])
    mounted = {m["name"] for c in containers for m in c.get("volumeMounts") or []}
    for v in pod.get("volumes") or []:
        if v["name"] not in mounted:
            continue
        if "secret" in v:
            out.add(("Secret", v["secret"]["secretName"]))
        if "configMap" in v:
            out.add(("ConfigMap", v["configMap"]["name"]))
        for s in (v.get("projected") or {}).get("sources") or []:
            if "secret" in s:
                out.add(("Secret", s["secret"]["name"]))
            if "configMap" in s:
                out.add(("ConfigMap", s["configMap"]["name"]))
    for c in containers:
        for e in c.get("env") or []:
            f = e.get("valueFrom") or {}
            if "secretKeyRef" in f:
                out.add(("Secret", f["secretKeyRef"]["name"]))
            if "configMapKeyRef" in f:
                out.add(("ConfigMap", f["configMapKeyRef"]["name"]))
        for e in c.get("envFrom") or []:
            if "secretRef" in e:
                out.add(("Secret", e["secretRef"]["name"]))
            if "configMapRef" in e:
                out.add(("ConfigMap", e["configMapRef"]["name"]))
    return out


def check(name, docs):
    """(findings, pairs asked, exceptions met) of one chart's render."""
    objects = {}
    for source, d in docs:
        if d["kind"] in ("Secret", "ConfigMap"):
            objects[(d["kind"], d["metadata"]["name"])] = source
        if d["kind"] == "ExternalSecret":
            target = (d["spec"].get("target") or {}).get("name") or d["metadata"]["name"]
            objects[("Secret", target)] = source
    found, asked, met = [], 0, set()
    for source, d in docs:
        if d["kind"] not in WORKLOADS:
            continue
        template = d["spec"]["template"]
        annotations = (template.get("metadata") or {}).get("annotations") or {}
        hashed = {str(v)[len(MARK):] for v in annotations.values() if str(v).startswith(MARK)}
        for kind, obj in sorted(reads(template["spec"])):
            if (kind, obj) not in objects:
                continue
            asked += 1
            origin = objects[(kind, obj)]
            if origin == source:
                key = "secret-etc-hash" if kind == "Secret" else "configmap-bin-hash"
                ok = bool(HEX.match(str(annotations.get(key, ""))))
            else:
                key = origin
                ok = origin in hashed
            if ok:
                continue
            if (name, kind, obj) in NO_RESTART:
                met.add((name, kind, obj))
                continue
            found.append("%s: %s/%s reads %s %s (templates/%s) and no annotation hashes it (%s), so a change does not "
                         "restart it" % (name, d["kind"], d["metadata"]["name"], kind, obj, origin, key))
    return found, asked, met


def main():
    if shutil.which("helm") is None:
        raise SystemExit("FAILED MEASUREMENT: helm not on PATH")
    base = os.path.join(ROOT, "blueprints")
    names = sorted(n for n in os.listdir(base)
                   if n != "openstack" and os.path.isfile(os.path.join(base, n, "chart", "Chart.yaml"))
                   and os.path.isdir(os.path.join(base, n, "chart", "templates"))
                   and any(f.startswith(("deployment", "statefulset", "daemonset"))
                           for f in os.listdir(os.path.join(base, n, "chart", "templates"))))
    if len(names) < 30:
        raise SystemExit("FAILED MEASUREMENT: only %d chart(s) with a workload found" % len(names))
    failures, total, met = [], 0, set()
    with tempfile.TemporaryDirectory() as tmp:
        for n in names:
            found, asked, m = check(n, render(n, stage(n, tmp)))
            failures += found
            total += asked
            met |= m
            if bool(asked) == (n in READS_NOTHING):
                failures.append("%s: %s" % (n, "is listed in READS_NOTHING and a pod of it reads %d object(s)" % asked if asked
                                            else "no pod was seen to read an object of its chart, so nothing was checked"))
        failures += ["NO_RESTART names %s %s of %s, which no pod reads without a hash: delete the entry" % (k, o, c)
                     for c, k, o in sorted(set(NO_RESTART) - met)]
        for chart, fault, expect in (
                ("keystone", ("templates/deployment-api.yaml", r"secret-etc-hash:"), "keystone-etc"),
                ("neutron", ("charts/helm-toolkit/templates/utils/_daemonset_overrides.tpl", r'annotations "secret-etc-hash"'),
                 "DaemonSet/neutron-"),
        ):
            work = stage(chart, tmp)
            if fault[0].startswith("charts/"):
                path = os.path.join(work, fault[0])
                lines = open(path).read().splitlines(True)
                kept = [l for l in lines if not re.search(fault[1], l)]
                if len(kept) == len(lines):
                    raise SystemExit("FAILED MEASUREMENT: the planted fault changes nothing in %s" % fault[0])
                open(path, "w").write("".join(kept))
            else:
                work = stage(chart, tmp, fault)
            if not any(expect in f for f in check(chart, render(chart, work))[0]):
                failures.append("planted fault not reported: %s without %s" % (chart, fault[1]))
    if failures:
        for f in failures:
            print("FAIL: " + f)
        sys.exit(1)
    print("OK: %d chart(s), %d read(s) of a chart's own ConfigMap or Secret, each hashed by an annotation; 2 planted faults reported"
          % (len(names), total))


main()
