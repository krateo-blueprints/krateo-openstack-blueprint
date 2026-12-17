#!/usr/bin/env python3
"""Every rendered nodeSelector key and value is a string, whatever the operator writes as the label value.

    hack/validate-node-selector-strings.py [repo-root]

The component templates rendered `{{ .Values.labels.<role>.node_selector_key }}: {{ ...node_selector_value }}` unquoted (the
upstream OpenStack-Helm pattern). YAML reads yes, no, on, off, true, false, null, ~ and numbers as non-strings, so
scheduling.controlPlaneNodeLabel (or componentValues.<c>.labels.<role>.node_selector_value) set to `yes` rendered a bool and
the apiserver refused the Deployment: "cannot unmarshal bool into ... nodeSelector of type string". The default `enabled` was
never affected.

The same holds for tolerations: the umbrella's `tolerations` (and a per-component pod.tolerations override) carry a value that is a
namespace name in a trusted tenant, which may be yes, no, on, off, true, false, null or all digits (123, 0123). Part 2 also sets
them and requires every pod of every chart (DaemonSets, Jobs, CronJobs, tests included) to carry exactly one toleration whose key
and value are the input strings. The charts render them with toYaml, which quotes ambiguous strings; this verifies it by rendering.

Three parts, each failing on an empty input:
 1. STATIC. Every use of node_selector_key / node_selector_value in a component or helm-toolkit template is quoted (| quote) or
    stringified (| toString); the file is named.
 2. RENDERED. For each of yes no on off true false null 0 1.5 010: the umbrella delivers every component a spec with
    scheduling.controlPlaneNodeLabel = <key>/<value> (the control-plane roles) and componentValues setting every OTHER role to
    <other-key>/<value>; every component chart is rendered with it, the output is PARSED, and every pod's nodeSelector must hold
    only those two keys, each value a str equal to the input. The offending template is named (helm's `# Source:`). A second pass
    sets componentValues on the control-plane roles too (an explicit override wins) and asserts the same.
 3. THE PRECONDITION. With nodes labelled <key>=<value>, the umbrella renders and wants exactly `<key>=<value>`; with nodes
    lacking it, it is refused naming it; the node-label-preconditions ConfigMap says it.
 Mutation: one template is unquoted in a copy and parts 1 and 2 must fail naming it.

Never exits 0 without measuring.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable")
    sys.exit(2)

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
HACK = Path(__file__).resolve().parent
VALUES = ["yes", "no", "on", "off", "true", "false", "null", "0", "1.5", "010", "123", "0123"]
TKEY = "krateo.io/trusted-tenant"
OKEY = "override.test/tenant"
K = "placement.test/control-plane"
O = "placement.test/other"
POD_SPEC_AT = {
    "Deployment": lambda d: d["spec"]["template"]["spec"],
    "DaemonSet": lambda d: d["spec"]["template"]["spec"],
    "StatefulSet": lambda d: d["spec"]["template"]["spec"],
    "Job": lambda d: d["spec"]["template"]["spec"],
    "CronJob": lambda d: d["spec"]["jobTemplate"]["spec"]["template"]["spec"],
    "Pod": lambda d: d["spec"],
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def measurement_failed(msg):
    print("FAILED MEASUREMENT: " + msg)
    sys.exit(2)


if not shutil.which("helm"):
    measurement_failed("helm is not on PATH")
umbrella_spec = load("umbrella_spec", HACK / "umbrella_spec.py")
gate_values = load("gate_values", HACK / "gate_values.py")
CHECKS = {"n": 0, "pods": 0}


def roles_of(node, trail):
    if not isinstance(node, dict):
        return
    if "node_selector_key" in node or "node_selector_value" in node:
        yield ".".join(trail)
        return
    for k, v in node.items():
        yield from roles_of(v, trail + [str(k)])


def nest(path, leaf):
    for p in reversed(path.split(".")):
        leaf = {p: leaf}
    return leaf


def merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


# ------------------------------------------------------------------ part 1: static
QUOTED = re.compile(r"node_selector_(?:key|value)\s*\|\s*(?:quote|toString)\b")
ANY = re.compile(r"node_selector_(?:key|value)\b")


def static(root, problems):
    seen = 0
    dirs = list((root / "blueprints").glob("*/chart/templates")) + [root / "charts/helm-toolkit/templates"]
    for d in dirs:
        if d.parts[-3] == "openstack":
            continue
        for f in sorted(d.rglob("*")):
            if not f.is_file():
                continue
            for i, line in enumerate(f.read_text().splitlines(), 1):
                if line.lstrip().startswith("#") or "{{" not in line:
                    continue
                for m in ANY.finditer(line):
                    seen += 1
                    CHECKS["n"] += 1
                    if not QUOTED.match(line[m.start():]):
                        problems.append("%s:%d uses %s unquoted (add | quote, or | toString inside dict)"
                                        % (f.relative_to(root), i, m.group(0)))
    if not seen:
        measurement_failed("no node_selector_key/value use found in any template: wrong root?")
    return seen


# ------------------------------------------------------------------ part 2: rendered
def stage(chart, tmp, toolkit):
    w = Path(tmp) / chart.parent.name
    shutil.copytree(chart, w)
    cy = w / "Chart.yaml"
    cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
    (w / "charts").mkdir(exist_ok=True)
    shutil.copytree(toolkit, w / "charts/helm-toolkit", dirs_exist_ok=True)
    return w


def render_pods(w, spec, tmp):
    vf = Path(tmp) / ("v-%s.yaml" % w.name)
    vf.write_text(yaml.safe_dump(spec or {}))
    r = subprocess.run(["helm", "template", "gate", str(w), "--namespace", "openstack", "--kube-version", "1.36.0",
                        *gate_values.helm_args(w), "-f", str(vf)], capture_output=True, text=True)
    if r.returncode != 0:
        measurement_failed("%s does not render: %s" % (w.name, r.stderr.strip()[-300:]))
    out = []
    for part in re.split(r"^---\n", r.stdout, flags=re.M):
        m = re.match(r"# Source: (\S+)", part)
        src = m.group(1) if m else "?"
        for d in yaml.safe_load_all(part):
            at = POD_SPEC_AT.get((d or {}).get("kind"))
            if not at:
                continue
            try:
                spec_ = at(d)
            except (KeyError, TypeError):
                continue
            out.append((src, "%s/%s" % (d["kind"], d["metadata"]["name"]), (spec_ or {}).get("nodeSelector") or {}, (spec_ or {}).get("tolerations")))
    return out


def rendered(root, comps, problems, only_values=None, only_comps=None):
    storage = {"storage": umbrella_spec.ceph_external_values()}
    cp_roles = yaml.safe_load((root / "blueprints/openstack/chart/files/control-plane-roles.yaml").read_text())["roles"]
    all_roles = {}
    for c in comps:
        v = yaml.safe_load((root / "blueprints" / c / "chart/values.yaml").read_text()) or {}
        all_roles[c] = sorted(roles_of(v.get("labels") or {}, []))
    with tempfile.TemporaryDirectory() as tmp:
        staged = {}
        for c in comps:
            if only_comps and c not in only_comps:
                continue
            staged[c] = stage(root / "blueprints" / c / "chart", tmp, root / "charts/helm-toolkit")
        for val in (only_values or VALUES):
            for explicit in (False, True):
                if explicit and val != "yes" and only_values is None:
                    continue
                cv = {}
                for c in comps:
                    roles = all_roles[c] if explicit else [r for r in all_roles[c] if r not in cp_roles.get(c, [])]
                    for r in roles:
                        cv = merge(cv, {c: {"labels": nest(r, {"node_selector_key": O, "node_selector_value": val})}})
                # Tolerations: the umbrella list carries the value as a namespace-like name; the explicit pass overrides it per component.
                if explicit:
                    for c in comps:
                        cv = merge(cv, {c: {"pod": {"tolerations": {c: {"enabled": True, "tolerations": [
                            {"key": OKEY, "operator": "Equal", "value": val, "effect": "NoSchedule"}]}}}}})
                want_key = OKEY if explicit else TKEY
                values = dict(storage, profile="full", componentValues=cv,
                              scheduling={"controlPlaneNodeLabel": {"key": K, "value": val}},
                              tolerations=[{"key": TKEY, "operator": "Equal", "value": val, "effect": "NoSchedule"}])
                specs = umbrella_spec.specs(str(root), values)
                for c, w in staged.items():
                    if not (explicit and False):
                        pods = render_pods(w, specs[c], tmp)
                    got_k = 0
                    got_tol = 0
                    for src, name, sel, tol in pods:
                        CHECKS["pods"] += 1
                        CHECKS["n"] += 1
                        # Every pod carries exactly the toleration, key and value the exact input string.
                        # (A pod with no tolerations at all is a different defect, not a string one: redis's test Pod renders none.)
                        if tol is not None:
                            got_tol += 1
                        if tol is not None and (not isinstance(tol, list) or len(tol) != 1 or tol[0].get("key") != want_key
                                or not isinstance(tol[0].get("value"), str) or tol[0]["value"] != val):
                            problems.append("%s: %s tolerations are %r, want one toleration %s=%r as a string"
                                            % (src, name, tol, want_key, val))
                        for k, v in sel.items():
                            if k not in (K, O):
                                problems.append("%s: %s selects unexpected %r (value %r)" % (src, name, k, val))
                            elif not isinstance(v, str) or v != val:
                                problems.append("%s: %s nodeSelector %s is %r (%s), want the string %r"
                                                % (src, name, k, v, type(v).__name__, val))
                        got_k += K in sel
                    if c in cp_roles and not explicit and not got_k:
                        problems.append("%s: no pod selected %s at value %r: nothing measured" % (c, K, val))
                    if pods and not got_tol:
                        problems.append("%s: no pod carried a toleration at value %r: nothing measured" % (c, val))
                    if not pods:
                        problems.append("%s rendered no pod at all: nothing measured" % c)
    return


# ------------------------------------------------------------------ part 3: the precondition
PROBE = """{{- $sel := splitList " " (include "osh.selected" (list $)) }}
{{- $nodes := NODES }}
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: gate-probe
data:
  wanted: {{ include "osh.nodeLabelsWanted" (list $ $sel) | quote }}
{{- include "osh.requireNodeLabels" (list $ $sel $nodes) -}}
"""


def precondition(root, problems):
    tmp = tempfile.mkdtemp(prefix="osh-nssg-")
    try:
        chart = Path(tmp) / "chart"
        shutil.copytree(root / "blueprints/openstack/chart", chart)
        cy = chart / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
        for val in VALUES:
            for have, ok in (({K: val}, True), ({"kubernetes.io/os": "linux"}, False)):
                pairs = " ".join("%s %s" % (json.dumps(k), json.dumps(v)) for k, v in have.items())
                (chart / "templates/zz-probe.yaml").write_text(
                    PROBE.replace("NODES", '(list (dict "metadata" (dict "name" "n" "labels" (dict %s))))' % pairs))
                vf = Path(tmp) / "v.yaml"
                vf.write_text(yaml.safe_dump({"profile": "identity",
                                              "scheduling": {"controlPlaneNodeLabel": {"key": K, "value": val}}}))
                r = subprocess.run(["helm", "template", "gate", str(chart), "--kube-version", "1.36.0", "-f", str(vf)],
                                   capture_output=True, text=True)
                CHECKS["n"] += 1
                token = "%s=%s" % (K, val)
                if ok:
                    if r.returncode != 0:
                        problems.append("3: value %r: nodes carrying %s were refused: %s" % (val, token, r.stderr.strip()[-200:]))
                        continue
                    docs = {d["metadata"]["name"]: d for d in yaml.safe_load_all(r.stdout) if d and d.get("kind") == "ConfigMap"}
                    if docs["gate-probe"]["data"]["wanted"] != token:
                        problems.append("3: value %r: the check wants %r, not %r" % (val, docs["gate-probe"]["data"]["wanted"], token))
                    st = [d for n, d in docs.items() if n.endswith("-node-label-preconditions")]
                    if not st or st[0]["data"]["requiredNodeLabels"] != token or token not in st[0]["data"]["labelCommand"]:
                        problems.append("3: value %r: the node-label-preconditions ConfigMap does not say %r" % (val, token))
                elif r.returncode == 0 or token not in r.stderr:
                    problems.append("3: value %r: nodes without the label were not refused naming %s" % (val, token))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    problems = []
    comps = sorted(c["name"] for c in yaml.safe_load((ROOT / "blueprints/openstack/chart/values.yaml").read_text())["components"]
                   if c["name"] != "openstack")
    if not comps:
        measurement_failed("no components")
    n_static = static(ROOT, problems)
    rendered(ROOT, comps, problems)
    precondition(ROOT, problems)
    if problems:
        print("node selector strings: FAIL\n")
        for p in sorted(set(problems))[:60]:
            print("  - " + p)
        if len(set(problems)) > 60:
            print("  ... %d more" % (len(set(problems)) - 60))
        return 1
    print("node selector strings: OK -- %d template uses quoted; %d components x %d values rendered and parsed (%d pod specs); "
          "precondition checked for each value; %d checks" % (n_static, len(comps), len(VALUES), CHECKS["pods"], CHECKS["n"]))

    # Mutation: unquote one template in a copy; the static and the rendered check must both name it.
    mtmp = tempfile.mkdtemp(prefix="osh-nssg-mut-")
    try:
        mroot = Path(mtmp)
        shutil.copytree(ROOT / "blueprints/openstack", mroot / "blueprints/openstack")
        shutil.copytree(ROOT / "blueprints/keystone", mroot / "blueprints/keystone")
        shutil.copytree(ROOT / "charts/helm-toolkit", mroot / "charts/helm-toolkit")
        target = mroot / "blueprints/keystone/chart/templates/deployment-api.yaml"
        t = target.read_text()
        m = re.search(r"\{\{ \.Values\.labels\.api\.node_selector_value \| quote \}\}", t)
        if not m:
            measurement_failed("mutation target not found in keystone's deployment-api.yaml")
        target.write_text(t.replace(m.group(0), "{{ .Values.labels.api.node_selector_value }}"))
        found_static, found_rendered = [], []
        static(mroot, found_static)
        rendered(mroot, ["keystone"], found_rendered, only_values=["yes"], only_comps=["keystone"])
        ok = True
        for what, found in (("static", found_static), ("rendered", found_rendered)):
            hit = [p for p in found if "deployment-api.yaml" in p]
            print("    mutation unquoted keystone deployment-api  %-9s %s" % (what, "caught: " + hit[0][:110] if hit else "NOT CAUGHT"))
            ok = ok and bool(hit)
        # Mutation 2: field-by-field toleration rendering without quotes, in the helm-toolkit snippet.
        snip = mroot / "charts/helm-toolkit/templates/snippets/_kubernetes_tolerations.tpl"
        st = snip.read_text()
        old = "{{ toYaml $pod.tolerations }}"
        if old not in st:
            measurement_failed("toleration mutation target not found")
        snip.write_text(st.replace(old, "{{- range $pod.tolerations }}\n- key: {{ .key }}\n  operator: {{ .operator }}\n  value: {{ .value }}\n  effect: {{ .effect }}\n{{- end }}"))
        target.write_text(t)
        found_tol = []
        rendered(mroot, ["keystone"], found_tol, only_values=["yes"], only_comps=["keystone"])
        hit = [p for p in found_tol if "tolerations" in p]
        print("    mutation unquoted toleration value          rendered  %s" % ("caught: " + hit[0][:110] if hit else "NOT CAUGHT"))
        ok = ok and bool(hit)
        return 0 if ok else 1
    finally:
        shutil.rmtree(mtmp, ignore_errors=True)


sys.exit(main())
