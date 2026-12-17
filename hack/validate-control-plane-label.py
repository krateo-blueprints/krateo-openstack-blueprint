#!/usr/bin/env python3
"""scheduling.controlPlaneNodeLabel moves every control-plane pod, and the node-label check with it.

Clusters whose node labels cannot be changed (generated nodes carrying only kubernetes.io/os, kubernetes.io/arch and
kubernetes.io/hostname) can never carry the charts' default openstack-control-plane=enabled, so profile identity could not
install on them: every pod selected on a label no node had, and the umbrella refused to render for the same reason. The
umbrella value replaces that label. This asserts, in five parts:

 1. THE ROLES ARE THE CHARTS'. files/control-plane-roles.yaml is generated from the component charts
    (hack/gen-control-plane-roles.py); --check must find it current.
 2. THE DEFAULT CHANGES NOTHING. At the default label no component's spec carries a `labels` key, with the value absent and
    with it written out in full: the spec each component receives is what it was before the setting existed
    (byte-identity against main is proved by diffing the renders, see the pull request).
 3. THE SETTING REACHES EXACTLY THE ROLES. With kubernetes.io/os=linux, each component in the file gets that label in every
    role listed and no other role; a component not in the file gets no labels at all; and an explicit
    componentValues.<c>.labels.<role> wins for its role.
 4. EVERY RENDERED POD FOLLOWS. The components profile=identity selects are rendered with the spec the umbrella delivers
    (Deployments, StatefulSets, DaemonSets, Jobs, CronJobs, hook Jobs, test pods): at the default every pod selects the old
    label (so the check can see it); with the setting every pod selects the new label and none selects the old one, or
    mentions it in an affinity. Then every chart is rendered both ways: the only difference between the two renders is the
    control-plane selector (the compute, openvswitch and network-node selectors are identical), and no pod of the set render
    selects the old label.
 5. THE PRECONDITION AND THE PODS CANNOT DISAGREE. With nodes that carry only standard labels: the setting renders and the
    default is refused; the nodes the check wants are the setting's, in the refusal, in the node-label-preconditions
    ConfigMap and in ha.enabled's three-node count; the other three labels are still required; a component all of whose
    control-plane roles componentValues sets is not checked against the setting, and one with a role left is.
 Mutations: each defect below is injected into a copy of the umbrella and the corresponding check must fail.

Never exits 0 without measuring.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import importlib.util
from pathlib import Path

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable")
    sys.exit(2)

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
HACK = ROOT / "hack"
TOOLKIT = ROOT / "charts/helm-toolkit"
OLD = ("openstack-control-plane", "enabled")
NEW = ("kubernetes.io/os", "linux")
SETTING = {"scheduling": {"controlPlaneNodeLabel": {"key": NEW[0], "value": NEW[1]}}}
STANDARD_NODES = [{"kubernetes.io/os": "linux", "kubernetes.io/arch": "arm64", "kubernetes.io/hostname": "node-%d" % i}
                  for i in range(3)]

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


for tool in ("helm",):
    if not shutil.which(tool):
        measurement_failed("%s is not on PATH" % tool)
if not (ROOT / "blueprints/openstack/chart/Chart.yaml").is_file():
    measurement_failed("no umbrella chart under %s" % ROOT)
umbrella_spec = load("umbrella_spec", HACK / "umbrella_spec.py")
gate_values = load("gate_values", HACK / "gate_values.py")

CHECKS = {"n": 0}


def chk():
    CHECKS["n"] += 1


def selectors(docs):
    """[(kind/name, nodeSelector dict, the pod spec's affinity text)] for every pod spec in rendered docs."""
    out = []
    for d in docs:
        at = POD_SPEC_AT.get(d.get("kind"))
        if not at:
            continue
        try:
            spec = at(d)
        except (KeyError, TypeError):
            continue
        out.append(("%s/%s" % (d["kind"], d["metadata"]["name"]), dict((spec or {}).get("nodeSelector") or {}),
                    json.dumps((spec or {}).get("affinity") or {})))
    return out


def render_chart(name, spec):
    chart = ROOT / "blueprints" / name / "chart"
    with tempfile.TemporaryDirectory() as tmp:
        w = Path(tmp) / "chart"
        shutil.copytree(chart, w)
        cy = w / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
        (w / "charts").mkdir(exist_ok=True)
        shutil.copytree(TOOLKIT, w / "charts/helm-toolkit", dirs_exist_ok=True)
        vf = Path(tmp) / "values.yaml"
        vf.write_text(yaml.safe_dump(spec or {}))
        r = subprocess.run(["helm", "template", "gate", str(w), "--namespace", "openstack", "--kube-version", "1.36.0",
                            *gate_values.helm_args(w), "-f", str(vf)], capture_output=True, text=True)
    if r.returncode != 0:
        measurement_failed("%s does not render with the spec the umbrella delivers: %s" % (name, r.stderr.strip()[-300:]))
    return [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)]


def mutated_root(mutate):
    """A copy of the umbrella chart in a throwaway root, mutated by `mutate(chart_dir)`. Only the umbrella is needed:
    umbrella_spec and the probes read nothing else."""
    tmp = tempfile.mkdtemp(prefix="osh-cplabel-")
    dst = Path(tmp) / "blueprints/openstack/chart"
    shutil.copytree(ROOT / "blueprints/openstack/chart", dst)
    mutate(dst)
    return Path(tmp)


def sub_once(path, old, new):
    t = path.read_text()
    if t.count(old) != 1:
        measurement_failed("a mutation expected %r exactly once in %s, found %d" % (old[:60], path.name, t.count(old)))
    path.write_text(t.replace(old, new))


# ------------------------------------------------------------------------------------------------ the umbrella probes
PROBE = """{{- $sel := splitList " " (include "osh.selected" (list $)) }}
{{- $nodes := NODES }}
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: gate-probe
data:
  wanted: {{ include "osh.nodeLabelsWanted" (list $ $sel) | quote }}
  missing: {{ include "osh.nodeLabelsMissing" (list $ $sel $nodes) | quote }}
{{- include "osh.requireNodeLabels" (list $ $sel $nodes) -}}
{{- include "osh.requireHaNodes" (list $ $nodes) -}}
"""


def node_literal(label_sets):
    if not label_sets:
        return "list"
    items = []
    for i, labels in enumerate(label_sets):
        pairs = " ".join("%s %s" % (json.dumps(k), json.dumps(v)) for k, v in sorted(labels.items()))
        items.append('(dict "metadata" (dict "name" "gate-node-%d" "labels" (dict %s)))' % (i, pairs))
    return "list " + " ".join(items)


class Probe:
    """The umbrella (the real one, or a mutated copy) plus a probe template over a synthetic node list."""

    def __init__(self, root):
        self.tmp = tempfile.mkdtemp(prefix="osh-cplabel-probe-")
        self.chart = Path(self.tmp) / "chart"
        shutil.copytree(Path(root) / "blueprints/openstack/chart", self.chart)
        cy = self.chart / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))

    def run(self, nodes, values):
        (self.chart / "templates/zz-gate-probe.yaml").write_text(PROBE.replace("NODES", node_literal(nodes)))
        vf = Path(self.tmp) / "v.yaml"
        vf.write_text(yaml.safe_dump(values))
        try:
            r = subprocess.run(["helm", "template", "gate", str(self.chart), "--namespace", "openstack",
                                "--kube-version", "1.36.0", "-f", str(vf)], capture_output=True, text=True)
        finally:
            (self.chart / "templates/zz-gate-probe.yaml").unlink(missing_ok=True)
        data = None
        if r.returncode == 0:
            for d in yaml.safe_load_all(r.stdout):
                if d and d.get("metadata", {}).get("name") == "gate-probe":
                    data = d["data"]
                    state = [x for x in yaml.safe_load_all(r.stdout)
                             if x and str(x.get("metadata", {}).get("name", "")).endswith("-node-label-preconditions")]
                    data = dict(data, state=(state[0]["data"] if state else None))
        return r, data

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def tok(k, v):
    return "%s=%s" % (k, v)


def check_umbrella(root, problems):
    """Parts 2, 3 and 5 against the umbrella under `root`; appends to problems."""
    roles_file = yaml.safe_load((Path(root) / "blueprints/openstack/chart/files/control-plane-roles.yaml").read_text())
    roles = roles_file["roles"]
    names = sorted(c["name"] for c in yaml.safe_load((Path(root) / "blueprints/openstack/chart/values.yaml").read_text())["components"])
    storage = {"storage": umbrella_spec.ceph_external_values()}
    base_values = dict(storage, profile="full")

    # 2. the default changes nothing
    absent = umbrella_spec.specs(str(root), base_values)
    written = umbrella_spec.specs(str(root), dict(base_values, scheduling={"controlPlaneNodeLabel": {"key": OLD[0], "value": OLD[1]}}))
    chk()
    if absent != written:
        problems.append("2: writing the default label out changes a component's spec: %s" % sorted(k for k in absent if absent[k] != written.get(k)))
    for n in names:
        chk()
        if "labels" in absent.get(n, {}):
            problems.append("2: at the default, %s's spec carries `labels` (%s); the setting must pass nothing there" % (n, list(absent[n]["labels"])))

    # 3. the setting reaches exactly the roles
    setspecs = umbrella_spec.specs(str(root), dict(base_values, **SETTING))
    for n in names:
        chk()
        got = setspecs.get(n, {}).get("labels")
        if n not in roles:
            if got:
                problems.append("3: %s is in no role list and still receives labels %s" % (n, got))
            continue
        want = {}
        for path in roles[n]:
            leaf = {"node_selector_key": NEW[0], "node_selector_value": NEW[1]}
            for p in reversed(path.split(".")):
                leaf = {p: leaf}
            want = _merge(want, leaf)
        if got != want:
            problems.append("3: %s receives labels %s, want exactly the listed roles %s" % (n, got, want))
    # explicit componentValues wins, for its role alone
    ov = dict(base_values, **SETTING, componentValues={"keystone": {"labels": {"api": {"node_selector_key": "x/y", "node_selector_value": "z"}}}})
    k = umbrella_spec.specs(str(root), ov).get("keystone", {}).get("labels", {})
    chk()
    if k.get("api") != {"node_selector_key": "x/y", "node_selector_value": "z"} or k.get("job", {}).get("node_selector_key") != NEW[0]:
        problems.append("3: an explicit componentValues label does not win for its role alone: %s" % k)

    # 5. the precondition
    probe = Probe(root)
    try:
        ident = {"profile": "identity"}
        std = STANDARD_NODES
        chk()
        r, d = probe.run(std, dict(ident, **SETTING))
        if r.returncode != 0 or d is None:
            problems.append("5: profile=identity with the setting is refused on nodes that carry only standard labels: %s" % r.stderr.strip()[-300:])
        else:
            if d["wanted"] != tok(*NEW):
                problems.append("5: the identity render wants %r, want %r" % (d["wanted"], tok(*NEW)))
            if not d["state"] or d["state"].get("requiredNodeLabels") != tok(*NEW) or tok(*NEW) not in d["state"].get("labelCommand", ""):
                problems.append("5: the node-label-preconditions ConfigMap says %s, not the setting" % d["state"])
        chk()
        r, d = probe.run(std, ident)
        if r.returncode == 0 or tok(*OLD) not in r.stderr:
            problems.append("5: the default on nodes with only standard labels was not refused naming %s (exit %d)" % (tok(*OLD), r.returncode))
        chk()
        r, d = probe.run([{OLD[0]: OLD[1]}], dict(ident, **SETTING))
        if r.returncode == 0 or tok(*NEW) not in r.stderr or "kubectl label --overwrite nodes --all " + tok(*NEW) not in r.stderr:
            problems.append("5: with the setting, nodes carrying only the old label were not refused naming %s and its command" % tok(*NEW))
        chk()
        r, d = probe.run([{NEW[0]: NEW[1]}], dict(ident, **SETTING))
        if r.returncode != 0:
            problems.append("5: with the setting, nodes carrying the new label were refused: %s" % r.stderr.strip()[-200:])
        # the other three labels are untouched and still required
        chk()
        r, d = probe.run([{NEW[0]: NEW[1]}], dict(storage, profile="full", **SETTING))
        want_full = {tok(*NEW), "openstack-compute-node=enabled", "openvswitch=enabled", "openstack-network-node=enabled"}
        if r.returncode == 0:
            problems.append("5: profile=full with the setting passes on nodes lacking the compute, openvswitch and network labels")
        else:
            for t in want_full - {tok(*NEW)}:
                if t not in r.stderr:
                    problems.append("5: profile=full with the setting no longer requires %s" % t)
            if tok(*OLD) in r.stderr:
                problems.append("5: profile=full with the setting still names %s" % tok(*OLD))
        # componentValues: all roles set -> not checked against the setting; a role left -> checked
        mem = {"enabled": ["memcached"], "scheduling": SETTING["scheduling"]}
        chk()
        r, d = probe.run([{"kubernetes.io/hostname": "n"}], dict(mem, componentValues={"memcached": {"labels": {"server": {"node_selector_key": "a/b", "node_selector_value": "c"}}}}))
        if r.returncode != 0 or d["wanted"] != "":
            problems.append("5: memcached with every control-plane role set by componentValues is still checked against the setting: %r" % (d or r.stderr[-200:],))
        chk()
        r, d = probe.run([{"kubernetes.io/hostname": "n"}], mem)
        if r.returncode == 0 or d is not None:
            problems.append("5: memcached following the setting passed on a node without the label")
        ks = {"enabled": ["keystone"], "scheduling": SETTING["scheduling"],
              "componentValues": {"keystone": {"labels": {"api": {"node_selector_key": "a/b", "node_selector_value": "c"}}}}}
        chk()
        r, d = probe.run([{"kubernetes.io/hostname": "n"}], ks)
        if r.returncode == 0 or tok(*NEW) not in r.stderr:
            problems.append("5: keystone with one role left on the setting is not checked against it")
        # ha.enabled counts the setting
        ha = dict(ident, ha={"enabled": True}, **SETTING)
        chk()
        r, d = probe.run(std, ha)
        if r.returncode != 0:
            problems.append("5: ha.enabled with the setting refuses three nodes carrying it: %s" % r.stderr.strip()[-200:])
        chk()
        r2, _ = probe.run([{OLD[0]: OLD[1], NEW[0]: NEW[1]}] * 2 + [{OLD[0]: OLD[1]}], ha)
        if r2.returncode == 0:
            problems.append("5: ha.enabled with the setting counted the old label (two nodes carry the new one)")
    finally:
        probe.close()


def _merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def check_pods(root, comps, problems, differential):
    """Part 4: rendered pods of `comps`, with the spec the umbrella (under `root`) delivers."""
    storage = {"storage": umbrella_spec.ceph_external_values()}
    dflt = umbrella_spec.specs(str(root), dict(storage, profile="full"))
    setd = umbrella_spec.specs(str(root), dict(storage, profile="full", **SETTING))
    total = 0
    for n in comps:
        before = selectors(render_chart(n, dflt[n]))
        after = selectors(render_chart(n, setd[n]))
        total += len(after)
        chk()
        if not before or len(before) != len(after):
            problems.append("4: %s renders %d pod specs by default and %d with the setting" % (n, len(before), len(after)))
            continue
        for (name, sel, aff) in before:
            if differential:
                continue
            if sel.get(OLD[0]) != OLD[1]:
                problems.append("4: at the default, %s selects %s, not %s (the check could not see the old label)" % (name, sel, tok(*OLD)))
        for (name, sel, aff) in after:
            if OLD[0] in sel or OLD[0] in aff or (not differential and sel.get(NEW[0]) != NEW[1]):
                problems.append("4: with the setting, %s of %s selects %s / affinity %s, want %s and not %s" % (name, n, sel, aff, tok(*NEW), tok(*OLD)))
        if differential:
            # the only difference between the two renders is the control-plane selector
            for (bn, bs, ba), (an, as_, aa) in zip(before, after):
                moved = {k: v for k, v in bs.items() if (k, v) == OLD}
                expect = {k: v for k, v in bs.items() if (k, v) != OLD}
                if moved:
                    expect[NEW[0]] = NEW[1]
                if as_ != expect or bn != an:
                    problems.append("4: %s: the setting changed %s to %s; only %s may move" % (bn, bs, as_, tok(*OLD)))
    return total


def main():
    problems = []

    # 1. the roles file is the charts'
    r = subprocess.run([sys.executable, str(HACK / "gen-control-plane-roles.py"), str(ROOT), "--check"],
                       capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    chk()
    if r.returncode != 0:
        problems.append("1: " + (r.stdout + r.stderr).strip())

    check_umbrella(ROOT, problems)

    ident = sorted(umbrella_spec.selected(str(ROOT), {"profile": "identity", "storage": umbrella_spec.ceph_external_values()}))
    chart_names = sorted(c["name"] for c in yaml.safe_load((ROOT / "blueprints/openstack/chart/values.yaml").read_text())["components"])
    pods_ident = check_pods(ROOT, ident, problems, differential=False)
    if len(ident) < 5 or pods_ident < 5:
        problems.append("4: the identity selection is %s with %d pod specs; expected the five identity components" % (ident, pods_ident))
    pods_all = check_pods(ROOT, [n for n in chart_names if n != "openstack"], problems, differential=True)

    if problems:
        print("control-plane node label: FAIL\n")
        for p in problems:
            print("  - %s\n" % p)
        return 1
    print("control-plane node label: OK -- %d checks; identity (%s): %d pod specs all moved; all charts: %d pod specs, only the "
          "control-plane selector differs" % (CHECKS["n"], ", ".join(ident), pods_ident, pods_all))

    # Mutations: each must be caught.
    muts = []

    def m_drop_role(c):
        p = c / "files/control-plane-roles.yaml"
        t = p.read_text()
        sub_once(p, "  keystone:\n  - api\n", "  keystone:\n")

    def m_extra_role(c):
        sub_once(c / "files/control-plane-roles.yaml", "roles:\n", "roles:\n  libvirt:\n  - agent.libvirt\n")

    def m_always_custom(c):
        sub_once(c / "templates/_scheduling.tpl", '(not (and (eq $key $roles.label.key) (eq $value $roles.label.value)))', "true")

    def m_precondition_ignores(c):
        sub_once(c / "templates/_scheduling.tpl", '{{- $out = append $out (dict "key" $label.key "value" $label.value "components" $comps) -}}',
                 '{{- $out = append $out (dict "key" ($p.key | toString) "value" ($p.value | toString) "components" ($p.components | default list)) -}}')

    def m_merge_over(c):
        sub_once(c / "templates/compositions.yaml", "{{- $ov = mergeOverwrite (fromJson .) (deepCopy $ov) }}\n{{- end }}\n{{- /* Re-run hooks",
                 "{{- $ov = mergeOverwrite (deepCopy $ov) (fromJson .) }}\n{{- end }}\n{{- /* Re-run hooks")

    def m_ha_old(c):
        sub_once(c / "templates/_helpers.tpl", "{{- if and $cp.custom (eq $key", "{{- if and false (eq $key")

    def m_ignore_overrides(c):
        sub_once(c / "templates/_scheduling.tpl", "(gt (len (include \"osh.controlPlaneFollowingRoles\" (list $top $c) | fromJsonArray)) 0)", "true")

    for name, fn, how in (
        ("a role missing from the generated file", m_drop_role, "pods"),
        ("a compute role added to the file", m_extra_role, "diff"),
        ("the default treated as custom", m_always_custom, "umbrella"),
        ("the precondition ignoring the setting", m_precondition_ignores, "umbrella"),
        ("the setting merged over componentValues", m_merge_over, "umbrella"),
        ("ha.enabled counting the old label", m_ha_old, "umbrella"),
        ("the precondition ignoring componentValues roles", m_ignore_overrides, "umbrella"),
    ):
        mroot = mutated_root(fn)
        found = []
        try:
            if how == "umbrella":
                check_umbrella(mroot, found)
            elif how == "diff":
                check_pods(mroot, ["libvirt"], found, differential=True)
            else:
                check_pods(mroot, ["keystone"], found, differential=False)
        except SystemExit:
            found.append("measurement failed")
        finally:
            shutil.rmtree(mroot, ignore_errors=True)
        muts.append((name, " ".join(found[0].split())[:110] if found else ""))
    escaped = [n for n, why in muts if not why]
    for n, why in muts:
        print("    mutation %-50s %s" % (n, "caught: " + why if why else "NOT CAUGHT"))
    if escaped:
        print("\n  - mutations the gate did not catch: %s" % ", ".join(escaped))
        return 1
    return 0


sys.exit(main())
