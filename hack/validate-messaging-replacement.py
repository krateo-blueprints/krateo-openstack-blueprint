#!/usr/bin/env python3
"""RabbitMQ 4.x never replaces a running 3.10 broker without agreement, and never opens its data (issue #618).

    hack/validate-messaging-replacement.py [repo-root] [--no-planted]

Releases up to 0.3.89 ran RabbitMQ 3.10 as StatefulSet rabbitmq-rabbitmq. It cannot be updated to 4.x in place, so 4.x is
a new, empty broker under names of its own, and the old one goes away with the messages in it.

  1. THE UMBRELLA. osh.requireBrokerReplacement is called with synthetic live objects: every combination that must be
     refused is, with the text that says what to do, and every state an agreed update passes through renders (a refusal in
     the middle would freeze the install half-way). Then compositions.yaml itself is rendered with osh.lookupNamed stood in
     to find the old StatefulSet: refused without messaging.replaceBroker and rendered with it, so the call is wired to
     the right names.
  2. THE RABBITMQ CHART, on its own: with a 3.10 StatefulSet stood in it is refused without broker.replaceExisting and
     renders with it; broker.name rabbitmq-rabbitmq is refused. Its StatefulSet, Service and volume claims have other names
     than 3.10's, and its Service does not select a 3.10 pod.
  3. RABBIT-INIT. Every rendered rabbit-init Job carries RABBITMQ_EXPECTED_HOST, the host of its own connection Secret.
     The script is run against a stand-in rabbitmqadmin: a connection that names another host ends it before any call;
     with the right host it declares the user, vhost and permissions and imports the policies, in the grammar of the
     rabbitmqadmin it finds (v1, a script; v2, a program).
  4. PLANTED CASES. Each change that would undo one of these is made in a copy, and this check must fail on it.

Fails when helm, bash or PyYAML is missing, and when any part finds nothing to check.
"""
import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
ROOT = os.path.abspath(ARGS[0] if ARGS else ".")
PLANTED = "--no-planted" not in sys.argv
BP = os.path.join(ROOT, "blueprints")
UMBRELLA = os.path.join(BP, "openstack", "chart")
TOOLKIT = os.path.join(ROOT, "charts", "helm-toolkit")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate_values  # noqa: E402
NS = "openstack"
for tool in ("helm", "bash"):
    if shutil.which(tool) is None:
        print("FAILED MEASUREMENT: %s not on PATH, so nothing was checked" % tool)
        sys.exit(2)
failures = []
counts = {}


def fail(msg):
    failures.append(msg)


def stage(src, tmp, name):
    dst = os.path.join(tmp, name)
    shutil.copytree(src, dst)
    cy = os.path.join(dst, "Chart.yaml")
    text = open(cy).read()
    open(cy, "w").write(text.replace("CHART_VERSION", "0.0.0-gate"))
    if "helm-toolkit" in text and not os.path.isdir(os.path.join(dst, "charts", "helm-toolkit")):
        os.makedirs(os.path.join(dst, "charts"), exist_ok=True)
        shutil.copytree(TOOLKIT, os.path.join(dst, "charts", "helm-toolkit"))
    return dst


def helm_template(chart, release, values):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump(values or {}, f)
    try:
        r = subprocess.run(["helm", "template", release, chart, "--namespace", NS, "--kube-version", "1.36.0",
                            *gate_values.helm_args(chart), "-f", f.name], capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    return r.returncode, r.stdout, r.stderr


def flat(text):
    return " ".join(text.split())


# --- 1. the umbrella ---
def part1(topo, tmp):
    u = stage(UMBRELLA, tmp, "umbrella-fn")
    probe = os.path.join(u, "templates", "zz-gate-replacement-probe.yaml")
    old, new, claim = topo["messagingLegacyStatefulset"], topo["messagingStatefulset"], \
        "rabbitmq-data-%s-0" % topo["messagingStatefulset"]
    agree = {"messaging": {"replaceBroker": True}}
    operator = {"messaging": {"backend": "operator"}}
    full = {"profile": "full"}
    # (label, values, live objects, the text the refusal must hold; None: it renders)
    cases = [
        ("a new install", full, "", None),
        ("a 3.10 broker, nobody agreed", full, "o", "replaceBroker: true"),
        ("a 3.10 broker and replaceBroker false", dict(full, messaging={"replaceBroker": False}), "o", "replaceBroker: true"),
        ("a 3.10 broker, agreed", dict(full, **agree), "o", None),
        ("mid-update: both brokers, agreed", dict(full, **agree), "on", None),
        ("mid-update: both brokers and the new claim, agreed", dict(full, **agree), "onc", None),
        ("updated, the agreement removed", full, "nc", None),
        ("updated, the agreement still set", dict(full, **agree), "nc", None),
        ("taken back and tried again, the first attempt's claim still there", dict(full, **agree), "oc", "Delete the claims"),
        ("taken back, the claim still there, nobody agreed", full, "oc", "replaceBroker: true"),
        ("operator mode, a new install", dict(full, **operator), "", None),
        ("operator mode on a 3.10 broker", dict(full, **operator), "o", "is for new installs"),
        ("operator mode on a 4.x chart-mode broker", dict(full, **operator), "nc", "is for new installs"),
        ("no rabbitmq component (identity)", {"profile": "identity"}, "o", None),
    ]

    def obj(on, name):
        return '(dict "metadata" (dict "name" "%s"))' % name if on else "dict"
    for label, vals, live, needle in cases:
        open(probe, "w").write(
            '{{- $sel := splitList " " (include "osh.selected" (list $)) }}\n'
            '{{- include "osh.requireBrokerReplacement" (list $ $sel (%s) (%s) (%s)) -}}\n'
            % (obj("o" in live, old), obj("n" in live, new), obj("c" in live, claim)))
        rc, _, err = helm_template(u, "openstack-gate", vals)
        if needle is None and rc != 0:
            fail("1: %s is refused: %s" % (label, flat(err)[:300]))
        elif needle is not None and rc == 0:
            fail("1: %s renders; it must be refused" % label)
        elif needle is not None and needle not in flat(err):
            fail("1: %s is refused without saying %r: %s" % (label, needle, flat(err)[:300]))
        counts["1"] = counts.get("1", 0) + 1
    # The real compositions.yaml, with the named lookup stood in: only the old StatefulSet exists.
    w = stage(UMBRELLA, tmp, "umbrella-wired")
    hp = os.path.join(w, "templates", "_helpers.tpl")
    text = open(hp).read()
    expr = 'lookup (index . 1) (index . 2) $top.Release.Namespace (index . 3) | default dict | toJson'
    if text.count(expr) != 1:
        fail("1: osh.lookupNamed no longer holds exactly one %r, so the wiring was not checked" % expr)
        return
    stood = ('ternary (dict "metadata" (dict "name" (index . 3))) dict (and (eq (index . 2) "StatefulSet") '
             '(eq (index . 3) "%s")) | toJson' % old)
    open(hp, "w").write(text.replace(expr, stood))
    rc, _, err = helm_template(w, "openstack-gate", full)
    if rc == 0 or "replaceBroker: true" not in flat(err):
        fail("1: compositions.yaml does not refuse a live %s without messaging.replaceBroker (rc %d): %s"
             % (old, rc, flat(err)[:200]))
    rc, _, err = helm_template(w, "openstack-gate", dict(full, **agree))
    if rc != 0:
        fail("1: compositions.yaml refuses a live %s although messaging.replaceBroker is set: %s" % (old, flat(err)[:300]))
    counts["1"] += 2


# --- 2. the rabbitmq chart ---
def part2(topo, tmp):
    r = stage(os.path.join(BP, "rabbitmq", "chart"), tmp, "rabbitmq")
    old = topo["messagingLegacyStatefulset"]
    rc, out, err = helm_template(r, "rabbitmq", {})
    if rc != 0:
        fail("2: the rabbitmq chart does not render at its defaults: %s" % flat(err)[:300])
        return
    docs = [d for d in yaml.safe_load_all(out) if d]
    sts = [d for d in docs if d["kind"] == "StatefulSet"]
    svcs = [d for d in docs if d["kind"] == "Service" and d["spec"].get("clusterIP") == "None"]
    if len(sts) != 1 or len(svcs) != 1:
        fail("2: want one StatefulSet and one headless Service, got %d and %d" % (len(sts), len(svcs)))
        return
    if sts[0]["metadata"]["name"] == old:
        fail("2: the StatefulSet is named %s, like the RabbitMQ 3.10 one: 4.x would open its volume" % old)
    if svcs[0]["metadata"]["name"] == "rabbitmq":
        fail("2: the Service is named rabbitmq, like the 3.10 broker's: clients of the previous release would reach 4.x")
    labels = sts[0]["spec"]["template"]["metadata"]["labels"]
    sel = svcs[0]["spec"]["selector"]
    if not all(labels.get(k) == v for k, v in sel.items()):
        fail("2: the Service's selector %s does not match the broker's own pods %s" % (sel, labels))
    legacy = {k: v for k, v in labels.items() if k != "krateo.io/broker"}
    if all(legacy.get(k) == v for k, v in sel.items()):
        fail("2: the Service's selector %s also matches a RabbitMQ 3.10 pod (%s)" % (sel, legacy))
    if sts[0]["spec"]["selector"]["matchLabels"].get("krateo.io/broker") != sts[0]["metadata"]["name"]:
        fail("2: the StatefulSet's selector does not tell its pods from a 3.10 broker's")
    rc, _, err = helm_template(r, "rabbitmq", {"broker": {"name": old}})
    if rc == 0 or "it cannot read" not in flat(err):
        fail("2: broker.name %s is not refused (rc %d): %s" % (old, rc, flat(err)[:200]))
    tpl = os.path.join(r, "templates", "_broker.tpl")
    text = open(tpl).read()
    expr = 'lookup "apps/v1" "StatefulSet" .Release.Namespace (include "rabbitmq.broker_legacy_name" .)'
    if text.count(expr) != 1:
        fail("2: _broker.tpl no longer looks up the 3.10 StatefulSet exactly once, so its refusal was not checked")
        return
    open(tpl, "w").write(text.replace(expr, '(dict "metadata" (dict "name" "%s"))' % old))
    rc, _, err = helm_template(r, "rabbitmq", {})
    if rc == 0 or "broker.replaceExisting: true" not in flat(err):
        fail("2: the rabbitmq chart renders beside a running 3.10 broker (rc %d): %s" % (rc, flat(err)[:200]))
    rc, _, err = helm_template(r, "rabbitmq", {"broker": {"replaceExisting": True}})
    if rc != 0:
        fail("2: the rabbitmq chart refuses although broker.replaceExisting is set: %s" % flat(err)[:300])
    counts["2"] = 1


# --- 3. rabbit-init ---
STUB = """for a in "$@"; do printf '%s\\037' "$a"; done >> "$STUB_LOG"; printf '\\n' >> "$STUB_LOG"
"""


def run_init(script, tmp, major, admin_host, user_host):
    d = tempfile.mkdtemp(dir=tmp)
    log = os.path.join(d, "calls")
    open(log, "w").close()
    stub = os.path.join(d, "rabbitmqadmin")
    # v1 is a script with an interpreter line, v2 a program without one: that is what rabbit-init looks at.
    open(stub, "w").write(("#!/bin/bash\n" if major == 1 else "") + STUB)
    os.chmod(stub, 0o755)
    sh = os.path.join(d, "rabbit-init.sh")
    open(sh, "w").write(script.replace("/tmp/rmq_definitions.json", os.path.join(d, "defs.json")))
    env = {"PATH": d + os.pathsep + os.environ["PATH"], "STUB_LOG": log, "LC_ALL": "C",
           "RABBITMQ_ADMIN_CONNECTION": "http://boss:adminpw@%s:15672/" % admin_host,
           "RABBITMQ_USER_CONNECTION": "http://svc:-user%%2Fpw@%s:15672/box" % user_host,
           "RABBITMQ_EXPECTED_HOST": "new.example",
           "RABBITMQ_AUXILIARY_CONFIGURATION": '{"policies": []}'}
    p = subprocess.run(["bash", sh], env=env, capture_output=True, text=True, timeout=60)
    calls = [[a for a in line.split("\037") if a] for line in open(log).read().splitlines()]
    return p.returncode, calls, p.stdout + p.stderr


def part3(topo, tmp, charts):
    script = None
    for chart in charts:
        w = stage(os.path.join(BP, chart, "chart"), tmp, "ri-" + chart)
        rc, out, err = helm_template(w, chart, {"endpoints": {"oslo_messaging": {"hosts": {
            "default": topo["messagingService"]}}}})
        if rc != 0:
            fail("3: %s does not render: %s" % (chart, flat(err)[:200]))
            continue
        docs = [d for d in yaml.safe_load_all(out) if d]
        secrets = {d["metadata"]["name"]: d.get("data") or {} for d in docs if d["kind"] == "Secret"}
        for d in docs:
            if d["kind"] == "ConfigMap" and "rabbit-init.sh" in (d.get("data") or {}):
                script = d["data"]["rabbit-init.sh"]
            if d["kind"] != "Job" or not d["metadata"]["name"].endswith("rabbit-init"):
                continue
            env = {e["name"]: e for e in d["spec"]["template"]["spec"]["containers"][0]["env"]}
            want = (env.get("RABBITMQ_EXPECTED_HOST") or {}).get("value")
            for k in ("RABBITMQ_ADMIN_CONNECTION", "RABBITMQ_USER_CONNECTION"):
                ref = env[k]["valueFrom"]["secretKeyRef"]
                url = base64.b64decode(secrets.get(ref["name"], {}).get(ref["key"], "")).decode()
                host = re.sub(r"[:/].*", "", url.rsplit("@", 1)[-1])
                if not want or host != want:
                    fail("3: %s's %s expects host %r, but its %s names %r: it would never finish, or finish on another "
                         "broker" % (chart, d["metadata"]["name"], want, k, host))
            counts["3 jobs"] = counts.get("3 jobs", 0) + 1
    if not script:
        fail("3: no rendered rabbit-init.sh to run")
        return
    for major in (1, 2):
        for label, a, b in (("the administrator's connection", "old.example", "new.example"),
                            ("the user's connection", "new.example", "old.example")):
            rc, calls, out = run_init(script, tmp, major, a, b)
            if rc == 0 or calls:
                fail("3: with %s still naming the previous broker, rabbit-init (rabbitmqadmin v%d) ends with %d after %d "
                     "call(s); it must stop before the first" % (label, major, rc, len(calls)))
            if "adminpw" in out or "user/pw" in out:
                fail("3: rabbit-init prints a password")
        rc, calls, out = run_init(script, tmp, major, "new.example", "new.example")
        if rc != 0:
            fail("3: rabbit-init fails with rabbitmqadmin v%d: %s" % (major, out[-300:]))
            continue
        text = [" ".join(c) for c in calls]
        want = {1: ("declare user name=svc password=-user/pw", "declare vhost name=box",
                    "declare permission vhost=box user=svc", "import "),
                2: ("users declare --name=svc --password=-user/pw", "vhosts declare --name=box",
                    "--vhost=box permissions declare --user=svc", "definitions import --file ")}[major]
        for needle in want:
            if not any(needle in t for t in text):
                fail("3: with rabbitmqadmin v%d no call holds %r: %s" % (major, needle, [t.replace("adminpw", "...") for t in text]))
        if not all("--host=new.example" in t for t in text):
            fail("3: with rabbitmqadmin v%d a call goes to another host" % major)
        counts["3 runs"] = counts.get("3 runs", 0) + 1


# --- 4. planted cases ---
def planted():
    H = "blueprints/openstack/chart/templates/_helpers.tpl"
    C = "blueprints/openstack/chart/templates/compositions.yaml"
    R = "blueprints/rabbitmq/chart/"
    INIT = "charts/helm-toolkit/templates/scripts/_rabbit-init.sh.tpl"
    cases = (
        ("the umbrella no longer asks", H, "{{- else if and $old (not $m.replaceBroker) -}}", "{{- else if false -}}"),
        ("the umbrella looks up another StatefulSet", C,
         '"apps/v1" "StatefulSet" .Values.haTopology.messagingLegacyStatefulset',
         '"apps/v1" "StatefulSet" .Values.haTopology.messagingService'),
        ("the refusal also stops an update that is under way", H,
         "{{- else if and $old (not $new) $claim -}}", "{{- else if and $old $claim -}}"),
        ("a leftover volume is used", H, "{{- else if and $old (not $new) $claim -}}", "{{- else if false -}}"),
        ("the chart alone no longer asks", R + "templates/statefulset.yaml",
         '{{- include "rabbitmq.require_replacement" $envAll }}\n', ""),
        ("the 3.10 Service name is back", R + "values.yaml", "      default: openstack-rabbitmq\n", "      default: rabbitmq\n"),
        ("the Service selects 3.10 pods too", R + "templates/service.yaml",
         '{{ include "rabbitmq.broker_label" $envAll | indent 4 }}\n', ""),
        ("rabbit-init takes whatever broker the Secret names", INIT,
         'if [ "${CONNECTION_HOST}" != "${RABBITMQ_EXPECTED_HOST}" ]', "if false"),
        ("rabbit-init speaks only the old rabbitmqadmin", INIT, "  RABBITMQADMIN_MAJOR=2\n", "  RABBITMQADMIN_MAJOR=1\n"),
    )
    caught = 0
    for label, path, old, new in cases:
        with tempfile.TemporaryDirectory() as t:
            for d in ("blueprints/openstack", "blueprints/rabbitmq", "blueprints/nova", "charts/helm-toolkit"):
                shutil.copytree(os.path.join(ROOT, d), os.path.join(t, d))
            f = os.path.join(t, path)
            text = open(f).read()
            if old not in text:
                fail("4: planted case %r finds nothing to change in %s" % (label, path))
                continue
            open(f, "w").write(text.replace(old, new))
            p = subprocess.run([sys.executable, os.path.abspath(__file__), t, "--no-planted"], capture_output=True, text=True)
            if p.returncode != 1 or "FAIL: " not in p.stdout:
                fail("4: planted case %r is not caught (rc %d): %s" % (label, p.returncode, (p.stdout + p.stderr)[-200:]))
            else:
                caught += 1
    counts["4"] = caught


def main():
    uv = yaml.safe_load(open(os.path.join(UMBRELLA, "values.yaml")))
    topo = uv.get("haTopology") or {}
    charts = [c for c in topo.get("messagingQuorum") or [] if os.path.isdir(os.path.join(BP, c, "chart"))]
    if not charts:
        print("FAILED MEASUREMENT: haTopology.messagingQuorum names no chart")
        sys.exit(2)
    with tempfile.TemporaryDirectory() as tmp:
        part1(topo, tmp)
        part2(topo, tmp)
        part3(topo, tmp, charts)
    if PLANTED and not failures:
        planted()
    for k in ["1", "2", "3 jobs", "3 runs"] + (["4"] if PLANTED and not failures else []):
        if not counts.get(k):
            fail("part %s checked nothing" % k)
    if failures:
        for f in failures:
            print("FAIL: " + f)
        sys.exit(1)
    print("OK: RabbitMQ 3.10 is replaced only on agreement (%d umbrella renders, and the chart alone); 4.x shares no name, "
          "selector or volume with it; %d rabbit-init Job(s) work on their own broker only, with both rabbitmqadmin "
          "versions; %d planted case(s) caught" % (counts["1"], counts["3 jobs"], counts.get("4", 0)))


main()
