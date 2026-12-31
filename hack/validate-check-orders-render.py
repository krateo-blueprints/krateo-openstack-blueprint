#!/usr/bin/env python3
"""hack/check-orders-render.sh and its Job: what they print for made-up orders, that they print no value of them, and
that each of their rules holds (a row per rule: with the rule removed, its row fails).

  python3 hack/validate-check-orders-render.py .

No cluster: a stand-in `kubectl` answers from a file, and a stand-in `helm` passes a render to the real one except where
a row makes it fail (killed, no space, silent, slow) or answer as another helm. The scripts under test have no option
for tests.
1. The filter, on helm messages written here: the render check's, the schema's in both helm phrasings, a `fail` of a
   template, a YAML error, and text it cannot read. A field path shows only the keys a chart's schema declares; nothing
   planted in a value or a key reaches the output. Which errors are a chart's refusal, and which are no answer.
2. The probe: for the same values, the components it selects and the spec it builds for each are those of
   hack/umbrella_spec.py, the gates' reading of the umbrella. The `global` core-provider adds. The rules of the bundle.
3. job.sh with the arguments and the ConfigMaps manifests.py prints, on this checkout's charts and made-up orders.
4. manifests.py: the objects.
5. wait.sh: only this run's result counts.
6. check-orders-render.sh, the wrapper: the order of its steps, and that it deletes what it made, also after an abort.
"""
import base64
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
TOOL = os.path.join(ROOT, "hack", "check-orders-render.sh")
HERE = os.path.join(ROOT, "hack", "check-orders-render")
PLANT_V = "KRPLANTVALUE7f3a9c1e"
PLANT_K = "KRPLANTKEY5d2b8e04"
failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or not detail else ": " + str(detail)[:600]))
    if not ok:
        failures.append(name)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


cor = load("check_orders_render", os.path.join(HERE, "check_orders_render.py"))
us = load("umbrella_spec", os.path.join(ROOT, "hack", "umbrella_spec.py"))
tmp = tempfile.mkdtemp(prefix="validate-cor-")
os.chmod(tmp, 0o700)
try:
    # ---- 1. the filter ---------------------------------------------------------------------------------------------
    schemas = {c: json.load(open(os.path.join(ROOT, "blueprints", c, "chart", "values.schema.json")))
               for c in ("openstack", "keystone", "rabbitmq")}
    dirs = {"openstack": os.path.join(ROOT, "blueprints/openstack/chart"),
            "keystone": os.path.join(ROOT, "blueprints/keystone/chart")}
    _, _, rules = cor.check_data(dirs["openstack"])
    check("1 the render check's rule names are read from its lists", {"lineBreaks", "pod.security_context"} <= rules)
    end = ". The platform allows such a field in the ConfigMap krateo-system/openstack-platform-limits: data.fields."
    cases = [
        ("a registry entry: the repository is dropped",
         "Error: execution error at (openstack/templates/x.yaml:1:2): Only the platform may set "
         "spec.componentValues.keystone.images.tags.keystone_api (registry.invalid/%s)%s" % (PLANT_V, end), "openstack",
         ["spec.componentValues.keystone.images.tags.keystone_api [registry]"]),
        ("a key below an open map shows as <key>",
         "Error: Only the platform may set spec.componentValues.keystone.conf.%s.x (a line break or a control "
         "character) [lineBreaks], spec.componentValues.keystone.conf.keystone.%s? (a key) [lineBreaks]%s"
         % (PLANT_K, PLANT_K, end), "openstack",
         ["spec.componentValues.keystone.conf.<key>.<key> [lineBreaks]",
          "spec.componentValues.keystone.conf.keystone.<key> (a key) [lineBreaks]"]),
        ("a rule the render check does not have is withheld",
         "Error: Only the platform may set spec.ociRepo [%s]%s" % (PLANT_V, end), "openstack",
         ["spec.ociRepo [rule withheld]"]),
        ("a schema error (helm 3.18 and later): the value is dropped",
         "Error: values don't meet the specifications of the schema(s) in the following chart(s):\nrabbitmq:\n"
         "jsonschema validation failed with 'file:///values.schema.json#'\n- at '/conf/enabled_plugins/0': '%s' does "
         "not match pattern '^[a-z][a-z0-9_]*$'\n- at '/conf/%s': got string, want object\n" % (PLANT_V, PLANT_K),
         "rabbitmq", ["spec.conf.enabled_plugins.0 [pattern]", "spec.conf.<key> [type]"]),
        ("a schema error (earlier helm)",
         "Error: values don't meet the specifications of the schema(s) in the following chart(s):\nrabbitmq:\n"
         "- conf.enabled_plugins.0: Does not match pattern '^[a-z][a-z0-9_]*$'\n", "rabbitmq",
         ["spec.conf.enabled_plugins.0 [pattern]"]),
        ("a schema line it cannot read is withheld",
         "Error: values don't meet the specifications of the schema(s) in the following chart(s):\nrabbitmq:\n"
         "- at '/conf/%s'x': got string, want object\n" % PLANT_K, "rabbitmq", ["message withheld"]),
        ("a template's fail is withheld, with its file",
         "Error: execution error at (keystone/templates/configmap-etc.yaml:12:3): you set %s" % PLANT_V, "keystone",
         ["message withheld (at keystone/templates/configmap-etc.yaml)"]),
        ("a file that is not the chart's is not named",
         "Error: execution error at (keystone/templates/%s.yaml:1:1): x" % PLANT_V, "keystone",
         ["message withheld"]),
        ("a YAML error is withheld", "Error: YAML parse error on keystone/templates/nope.yaml: line 3: %s" % PLANT_V,
         "keystone", ["message withheld"]),
        ("text it cannot read is withheld", "Error: %s %s" % (PLANT_V, PLANT_K), "keystone", ["message withheld"]),
    ]
    for name, text, chart, want in cases:
        got = cor.refusal(text, chart, dirs, schemas, rules)
        check("1 " + name, got == want and not any(PLANT_V in g or PLANT_K in g for g in got), got)
    def refuses(rc, text):
        return cor.chart_refusal(rc, text, dirs)
    at = "keystone/templates/configmap-etc.yaml"
    for name, text in (("a template's fail", "Error: execution error at (%s:12:3): x" % at),
                       ("a template error", "Error: template: %s:12:3: executing \"x\" at <y>: nil pointer" % at),
                       ("a YAML error", "Error: YAML parse error on %s: line 3" % at),
                       ("the values schema", "Error: %s\nkeystone:\n- at '/conf': got string, want object\n"
                        % cor.SCHEMA_HEADER),
                       ("a refusal after a warning", "level=WARN msg=x\nError: execution error at (%s:1:1): x" % at)):
        check("1 a refusal of the chart: " + name, refuses(1, text), text)
        check("1 no refusal when helm was killed: " + name, not refuses(-9, text) and not refuses(137, text), text)
    for name, text in (("no space", "Error: open /work/values/1.json: no space left on device"),
                       ("a chart that cannot be read", "Error: chart.yaml: input/output error"),
                       ("no memory", "fatal error: runtime: out of memory"), ("no text", ""),
                       ("a file that is not the chart's", "Error: execution error at (keystone/templates/no.yaml:1:1): x")):
        check("1 not a refusal: " + name, not refuses(1, text), text)
    check("1 the rules the render check names in its code are known", {"registry", "lineBreaks", "pod.mounts.hostPath",
                                                                     "images.local_registry"} <= rules)
    check("1 a hostPath entry shows its rule", cor.refusal(
        "Error: Only the platform may set spec.pod.mounts.x (hostPath) [pod.mounts.hostPath]" + end, "keystone", dirs,
        schemas, rules)[0].endswith("[pod.mounts.hostPath]"))
    check("1 a list index of a map is <key>, of a list is shown",
          cor.shown(["conf", "enabled_plugins", "3"], "rabbitmq", schemas) == "spec.conf.enabled_plugins.3"
          and cor.shown(["conf", "12"], "rabbitmq", schemas) == "spec.conf.<key>",
          [cor.shown(["conf", "enabled_plugins", "3"], "rabbitmq", schemas), cor.shown(["conf", "12"], "rabbitmq",
                                                                                      schemas)])
    check("1 the guard withholds a detail that holds a value of the order",
          cor.guard(["spec.x.%s [r]" % PLANT_V, "spec.y [r]"], {"a": PLANT_V}) == ["message withheld", "spec.y [r]"])

    # ---- 2. the probe against hack/umbrella_spec.py ------------------------------------------------------------------
    bundle = os.path.join(tmp, "bundle.tgz")
    r = subprocess.run(["bash", os.path.join(HERE, "bundle.sh"), "--repo-dir", ROOT, "--out", bundle],
                       capture_output=True, text=True)
    check("2 bundle.sh makes a bundle of this checkout", r.returncode == 0 and os.path.isfile(bundle), r.stderr[-400:])
    work = os.path.join(tmp, "probe")
    os.makedirs(os.path.join(work, "values"))

    # The ConfigMaps' parts as the Job mounts them.
    blob = open(bundle, "rb").read()
    SHA, VERSION = hashlib.sha256(blob).hexdigest(), "0.0.0-local"
    bparts = os.path.join(tmp, "parts")

    def lay(where, content, index):
        for n, k in enumerate(range(0, len(content), 700 * 1024)):
            os.makedirs(os.path.join(where, "%03d" % n))
            open(os.path.join(where, "%03d" % n, "part"), "wb").write(content[k:k + 700 * 1024])
        os.makedirs(os.path.join(where, "index"))
        open(os.path.join(where, "index", "sha256"), "w").write(index)
    lay(bparts, blob, SHA)

    class A:
        bundle_parts, expect_bundle_sha256 = bparts, SHA
    unpacked = cor.unpack_bundle(A, work)
    staged, nonce = cor.stage(unpacked, work, None)
    rd = cor.Renderer(staged, nonce, cor.schemas_of(staged), rules, work)
    for label, values in (("the defaults", {}),
                          ("keystone's conf and an explicit selection",
                           {"enabled": ["keystone"], "componentValues": {"keystone": {"conf": {"keystone": {
                               "DEFAULT": {"debug": True}}}}}})):
        _, sel, specs, _ = rd.probe("openstack", "openstack-gate", values)
        # bundle.sh versions a checkout's charts 0.0.0-local, umbrella_spec 0.0.0-gate: the same chart otherwise.
        specs = json.loads(json.dumps(specs).replace("0.0.0-local", "0.0.0-gate").replace("0-0-0-local", "0-0-0-gate"))
        try:
            want_specs, want_sel = us.specs(ROOT, values), us.selected(ROOT, values)
        except us.SpecError as e:
            want_specs, want_sel = None, str(e)[:200]
        check("2 the probe selects what umbrella_spec selects (%s)" % label, set(sel or []) == want_sel,
              [sel, want_sel])
        check("2 the probe builds the specs umbrella_spec builds (%s)" % label, specs == want_specs,
              sorted(set(specs or {}) ^ set(want_specs or {})))

    common = "spec.componentValues.keystone.conf.keystone.<key>.<key> [lineBreaks]"
    check("2 the guard does not withhold a path for a value that is a declared key or a component's name",
          cor.guard([common], {"a": "keystone", "b": "rabbitmq", "c": "DEFAULT"}, rd.allowed) == [common]
          and "keystone" in rd.allowed and "rabbitmq" in rd.allowed, cor.guard([common], {"a": "keystone"},
                                                                              rd.allowed))
    check("2 the guard still withholds a detail that holds another value of six signs or more",
          cor.guard(["spec.x.%s [r]" % PLANT_V], {"a": PLANT_V}, rd.allowed) == ["message withheld"])

    # core-provider's `global` (plumbing helm/utils/values.go:45): merged into spec.global, its keys winning.
    g = cor.with_global({"a": 1, "global": {"mine": 2, "compositionName": "other"}}, "ns", "n", "Openstack", "1.2.3")
    check("2 global: merged with the order's, core-provider's keys win", g["a"] == 1 and g["global"].get("mine") == 2
          and g["global"].get("compositionName") == "n", g)
    check("2 global: every key core-provider sets, all strings", set(g["global"]) - {"mine"} == {
        "compositionName", "compositionNamespace", "compositionId", "compositionApiVersion", "compositionGroup",
        "compositionKind", "compositionResource", "compositionInstalledVersion", "gracefullyPaused", "krateoNamespace"}
        and all(isinstance(v, str) for k, v in g["global"].items() if k != "mine"), g)

    # Made-up ids there cannot change a render: no template of the bundle names one of these keys.
    used = [f for d, _, fs in os.walk(unpacked) for f in fs if "/templates" in d and any(
        k in open(os.path.join(d, f), errors="replace").read() for k in set(g["global"]) - {"mine"})]
    check("2 global: no template reads a key core-provider sets", not used, used)

    # The bundle's rules, each on a copy with that one thing changed.
    def raises(what, f):
        try:
            f()
        except cor.ToolError as e:
            return what in str(e)
        except Exception:                       # it went on past the rule and broke later
            return False
        return False

    def staging(change):
        d = tempfile.mkdtemp(dir=tmp)
        for c in ("openstack", "keystone", "helm-toolkit"):
            shutil.copytree(os.path.join(unpacked, c), os.path.join(d, "b", c))
        change(os.path.join(d, "b"))
        os.makedirs(os.path.join(d, "w"))
        return lambda: cor.stage(os.path.join(d, "b"), os.path.join(d, "w"), None)

    def rewrite(path, old, new):
        def change(b):
            x = open(os.path.join(b, path)).read()
            assert old in x
            open(os.path.join(b, path), "w").write(x.replace(old, new))
        return change
    staging(lambda b: None)()
    check("2 a chart without a version stamp stops the run", raises("not stamped", staging(
        rewrite("keystone/Chart.yaml", "0.0.0-local", "CHART_VERSION"))))
    check("2 a render check that reads its ConfigMap elsewhere stops the run", raises("is not where it was", staging(
        rewrite("helm-toolkit/" + cor.TOOLKIT_CHECK, cor.LOOKUP, "x"))))
    check("2 a chart without the render check stops the run", raises("has no render check", staging(
        lambda b: os.unlink(os.path.join(b, "helm-toolkit", cor.TOOLKIT_CHECK)))))
    check("2 an umbrella without the render check stops the run", raises("has no render check", lambda: cor.check_data(
        os.path.join(unpacked, "keystone"))))
    for name, content, index, expect, what in (
            ("parts that differ from their index", blob, "0" * 64, SHA, "do not add up"),
            ("another run's bundle", blob, SHA, "0" * 64, "not the one this run was made for")):
        d = tempfile.mkdtemp(dir=tmp)
        lay(os.path.join(d, "p"), content, index)
        A.bundle_parts, A.expect_bundle_sha256 = os.path.join(d, "p"), expect
        check("2 %s stops the run" % name, raises(what, lambda: cor.unpack_bundle(A, d)))

    # ---- 3. job.sh on made-up orders -------------------------------------------------------------------------------
    V0 = "v0-0-0"

    def order(name, spec, ns="fixtures", version=V0):
        o = {"apiVersion": "composition.krateo.io/" + V0, "kind": "Openstack",
             "metadata": {"namespace": ns, "name": name}, "spec": spec}
        if version:
            o["metadata"]["labels"] = {"krateo.io/composition-version": version}
        return o

    def ks(conf=None, **kw):
        k = dict(kw)
        if conf is not None:
            k["conf"] = conf
        return {"componentValues": {"keystone": k}}

    rendering = [
        order("ok-defaults", {}),
        order("ok-planted", ks({"keystone": {"DEFAULT": {"krplant_option": PLANT_V}, PLANT_K: {"x": "1"}}})),
    ]
    refused = [
        order("cr-in-text", ks({"wsgi_keystone": "Listen 1\rListen 2\n"})),
        order("feff", ks({"keystone": {"DEFAULT": {"debug": "a\ufeffb"}}})),
        order("plugin-name", {"enabled": ["rabbitmq"],
                              "componentValues": {"rabbitmq": {"conf": {"enabled_plugins": [PLANT_V + ",x"]}}}}),
        order("null-listed", ks(pod={"security_context": None})),
        order("line-break", ks({"keystone": {"DEFAULT": {"debug": "a\nb"}}})),
        order("registry", ks(images={"tags": {"keystone_api": "registry.invalid/%s:1" % PLANT_V}})),
        order("planted-key", ks({"keystone": {PLANT_K: {"x": "a\n" + PLANT_V}}})),
        order("value-keystone", ks({"keystone": {"DEFAULT": {"krplant_name": "keystone", "krplant_other": PLANT_V,
                                                            "debug": "a\nb"}}})),
        order("global-text", {"global": PLANT_V}),
    ]

    # The stand-ins, first on PATH. kubectl answers from kubectl.json, helm behaves as helm.json says.
    fakes = os.path.join(tmp, "fakes")
    os.makedirs(fakes)
    real_helm = shutil.which("helm")
    open(os.path.join(fakes, "kubectl"), "w").write("""#!%s -I
import json, os, sys
s = json.load(open(%r))
a = sys.argv[1:]
def die(m):
    sys.stderr.write("Error from server " + m + "\\n"); sys.exit(1)
if a[0] == "version":
    print(json.dumps({"serverVersion": {"gitVersion": "v1.36.4"}})); sys.exit(0)
if a[0] == "api-versions":
    print("v1\\napps/v1"); sys.exit(0)
assert a[0] == "get" and a[2] == "-n", a
if a[1] == "configmap":
    if s.get("settings") == "forbidden": die("(Forbidden): configmaps is forbidden")
    if s.get("settings") is None: die("(NotFound): configmaps not found")
    print(json.dumps({"data": s["settings"]})); sys.exit(0)
ns, parts = a[3], a[1].split(".", 1)
v = "" if parts[1] == "composition.krateo.io" else parts[1][:-len(".composition.krateo.io")]
if ns in s.get("forbidden", []): die("(Forbidden): openstacks is forbidden")
if ns in s.get("garbage", []): print("{"); sys.exit(0)
served = s.get("served", ["v0-0-0"])
if v and v not in served:
    sys.stderr.write("error: the server doesn't have a resource type \\"x\\"\\n"); sys.exit(1)
v = v or served[0]
out = []
for o in s["orders"]:
    if o["metadata"]["namespace"] != ns: continue
    o = json.loads(json.dumps(o)); o["apiVersion"] = "composition.krateo.io/" + v
    for k in s.get("unknown", {}).get(v, []): o["spec"].pop(k, None)
    out.append(o)
print(json.dumps({"items": out}))
""" % (sys.executable, os.path.join(tmp, "kubectl.json")))
    open(os.path.join(fakes, "helm"), "w").write("""#!%s -I
import json, os, shutil, signal, sys, time
m = json.load(open(%r))
a = sys.argv[1:]
if a[0] == "version":
    print(m.get("version", %r) + "+gstandin"); sys.exit(0)
if a[:2] == ["template", "helm-control"]:
    if m.get("null") == "renders": sys.exit(0)
    sys.stderr.write("Error: " + %r + "\\n"); sys.exit(1)
f = m.get("fail", {}).get(a[1])
if m.get("keep"):
    shutil.copy(a[a.index("-f") + 1], os.path.join(m["keep"], "%%s-%%d.json" %% (os.path.basename(a[2]), os.getpid())))
if f == "killed": os.kill(os.getpid(), signal.SIGKILL)
if f == "space": sys.stderr.write("Error: write /work/x: no space left on device\\n"); sys.exit(1)
if f == "silent": sys.exit(1)
if f == "slow": time.sleep(30)
if f == "defaults": open(a[a.index("-f") + 1], "w").write("{}")
os.execv(%r, ["helm"] + a)
""" % (sys.executable, os.path.join(tmp, "helm.json"), cor.HELM_PIN, cor.SCHEMA_HEADER, real_helm))
    for x in ("kubectl", "helm"):
        os.chmod(os.path.join(fakes, x), 0o755)
    fake_path = fakes + os.pathsep + os.environ["PATH"]
    logs = []

    def run(orders, *extra, helm=None, expect_version=VERSION, expect_sha=SHA, namespaces=("fixtures",), hold="0", path=None, **state):
        """(exit, the result's lines, stderr) of job.sh; the container's own log is kept in `logs`."""
        json.dump(dict(state, orders=orders), open(os.path.join(tmp, "kubectl.json"), "w"))
        json.dump(helm or {}, open(os.path.join(tmp, "helm.json"), "w"))
        w = tempfile.mkdtemp(dir=tmp)
        ns = [x for n in namespaces for x in ("--namespace", n)]
        r = subprocess.run(["bash", os.path.join(HERE, "job.sh"), "--run-id", "validate1", "--bundle-parts", bparts,
                            "--expect-bundle-sha256", expect_sha, "--expect-version", expect_version, "--jobs", "4"]
                           + ns + list(extra), capture_output=True, text=True,
                           env=dict(os.environ, PATH=path or fake_path, CHECK_ORDERS_WORKDIR=w, CHECK_ORDERS_HOLD_SECONDS=hold))
        logs.append(r.stdout + r.stderr)
        f = os.path.join(w, "result", "output")
        out = open(f, newline="").read() if os.path.isfile(f) else ""
        ex = os.path.join(w, "result", "exit")
        want = "%d %s\n" % (r.returncode, hashlib.sha256(out.encode()).hexdigest())
        if hold == "0" and (not os.path.isfile(ex) or open(ex).read() != want):
            check("3 result/exit names the exit code and the result's sha256", False, want)
        left = sorted(os.listdir(w))
        if left != ["result"]:
            check("3 nothing but the result is left in the work directory", False, left)
        return r.returncode, out, r.stderr

    def clean(out, err):
        return PLANT_V not in out + err and PLANT_K not in out + err

    def summed(out, n, a, b, c):
        return out.splitlines()[-1:] == ["summary: %d orders, %d render, %d refused, %d not measured" % (n, a, b, c)]

    keep = os.path.join(tmp, "keep")
    os.makedirs(keep)
    rc, out, err = run(rendering + refused, helm={"keep": keep})
    lines = out.splitlines()

    def has(prefix, *parts):
        return any(x.startswith(prefix) and all(p in x for p in parts) for x in lines)
    check("3 exit 0 when every order was measured, refused ones included", rc == 0, out[-800:] + err[-400:])
    check("3 the summary counts orders", summed(out, len(rendering + refused), len(rendering), len(refused), 0),
          lines[-1:])
    check("3 nothing on stderr", err == "", err[-400:])
    check("3 neither planted value nor planted key appears in the result", clean(out, err))
    check("3 the first line names the run, the charts' version, the bundle and helm", lines[:1] and lines[0].startswith(
        "check-orders-render: run validate1; charts %s; bundle sha256 %s; helm %s; " % (VERSION, SHA, cor.HELM_PIN)),
        lines[:1])
    check("3 the result says what it does not cover", any(x.startswith("note: ") and "not covered" in x for x in lines))
    check("3 no order is called accepted: a render does not say that", "accept" not in out)
    check("3 the controls pass", "control: passed (one order renders, one is refused, as they must be)" in lines, out)
    check("3 an order of the defaults renders, every component",
          has("fixtures/ok-defaults openstack renders") and has("fixtures/ok-defaults keystone renders")
          and not has("fixtures/ok-defaults", "refused"), out)
    check("3 an order with the planted value and key in allowed fields renders",
          has("fixtures/ok-planted openstack renders") and has("fixtures/ok-planted keystone renders"), out)
    check("3 a carriage return alone in a text field is refused",
          has("fixtures/cr-in-text openstack refused:", "spec.componentValues.keystone.conf.", "[lineBreaks]"), out)
    check("3 U+FEFF is refused", has("fixtures/feff openstack refused:", "[lineBreaks]"), out)
    check("3 a plugin name of other signs is refused by rabbitmq's schema",
          has("fixtures/plugin-name rabbitmq refused:", "spec.conf.enabled_plugins.0 [pattern]"), out)
    check("3 null at a listed field is refused",
          has("fixtures/null-listed openstack refused:", "spec.componentValues.keystone.pod"), out)
    check("3 a line break in a one-line value is refused", has("fixtures/line-break openstack refused:",
                                                               "[lineBreaks]"), out)
    check("3 an image from another registry is refused, the repository not shown",
          has("fixtures/registry openstack refused:", "images.tags.keystone_api [registry]"), out)
    check("3 a refused field below a planted key shows <key>",
          has("fixtures/planted-key openstack refused:", "spec.componentValues.keystone.conf.keystone.<key>"), out)
    check("3 a refused umbrella checks no component", not has("fixtures/feff keystone"), out)
    check("3 a value \"keystone\" in the order does not withhold the path below componentValues.keystone",
          has("fixtures/value-keystone openstack refused:", "spec.componentValues.keystone.conf.keystone.", "[lineBreaks]")
          and not has("fixtures/value-keystone openstack refused: message withheld"), out)
    check("3 a spec.global that is no object is refused, as core-provider does",
          has("fixtures/global-text openstack refused: spec.global [type]"), out)
    kept = [json.load(open(os.path.join(keep, f))) for f in os.listdir(keep)]
    names = {(v.get("global") or {}).get("compositionKind") for v in kept}
    check("3 the umbrella and every component render with core-provider's global", len(kept) > 5 and None not in names
          and {"Openstack", "Keystone"} <= names, sorted(map(str, names)))

    # guard() in the real path: a filter that let a value through.
    class Pool:
        @staticmethod
        def submit(f, *a):
            class F:
                result = staticmethod(lambda: f(*a))
            return F
    real_refusal = cor.refusal
    cor.refusal = lambda *a: ["spec.x.%s,x [r]" % PLANT_V]     # both values hold it
    try:
        for name, i, comp in (("the umbrella", 7, "openstack"), ("a component", 2, "rabbitmq")):
            got = dict(rd.order("fixtures", "x", refused[i]["spec"], Pool))
            check("3 the guard withholds what the filter would let through (%s)" % name,
                  got.get(comp) == ["message withheld"], got.get(comp))
    finally:
        cor.refusal = real_refusal

    # helm that gives no answer: not measured, never refused, and the next order is still checked.
    two = rendering[:1] + refused[4:5]
    for mode, said in (("killed", "helm was stopped by signal 9"), ("space", "helm ended with exit 1 and no refusal"),
                       ("silent", "helm ended with exit 1 and no refusal")):
        rc, out, err = run([order("a-first", {})] + refused[4:5], helm={"fail": {"a-first": mode}})
        check("3 helm %s in the umbrella: the order is not measured, the next one is checked, exit 2" % mode,
              rc == 2 and "fixtures/a-first openstack not measured: " + said in out and summed(out, 2, 0, 1, 1)
              and "fixtures/line-break openstack refused:" in out and "a-first openstack refused" not in out, out[-600:])
    json.dump({"fail": {"keystone": "killed"}}, open(os.path.join(tmp, "helm.json"), "w"))
    old_path = os.environ["PATH"]
    os.environ["PATH"] = fake_path
    try:
        got = rd.component("keystone", "fixtures", "x", {}, "Keystone")
        check("3 helm killed in a component: not measured", isinstance(got, cor.Unmeasured)
              and cor.outcome([("openstack", None), ("keystone", got)]) == "not measured", got)
        json.dump({"fail": {"keystone": "slow"}}, open(os.path.join(tmp, "helm.json"), "w"))
        cor.HELM_TIMEOUT = 1
        got = rd.component("keystone", "fixtures", "x", {}, "Keystone")
        check("3 helm that does not finish: not measured", isinstance(got, cor.Unmeasured)
              and "did not finish" in str(got), got)
    finally:
        os.environ["PATH"], cor.HELM_TIMEOUT = old_path, 600

    # The controls, and the helm the run needs.
    def nothing_measured(out, orders):
        return ([x for x in out.splitlines() if x.startswith("fixtures/")]
                == sorted("fixtures/%s not measured" % o["metadata"]["name"] for o in orders)
                and summed(out, len(orders), 0, 0, len(orders)))
    for name, mode in (("the control that must be refused renders", {"control-refused": "defaults"}),
                       ("the control that must render does not", {"control-renders": "silent"})):
        rc, out, err = run(two, helm={"fail": mode})
        check("3 %s: exit 2, every order not measured" % name, rc == 2 and "control FAILED" in out
              and nothing_measured(out, two), out[-600:])
    rc, out, err = run(two, helm={"version": "v0.0.0"})
    check("3 another helm: exit 2, the first words say so, every order not measured", rc == 2 and out.startswith(
        "not measured: helm v0.0.0, the check needs %s " % cor.HELM_PIN) and nothing_measured(out, two), out[:300])
    rc, out, err = run(two, helm={"null": "renders"})
    check("3 another helm under the needed name: exit 2, every order not measured", rc == 2
          and "names itself" in out.splitlines()[0] and nothing_measured(out, two), out[:300])
    check("3 the check names core-provider's helm", cor.HELM_PIN == "v3.22.2", cor.HELM_PIN)

    # The release that was asked for.
    rc, out, err = run(two, expect_version="0.0.1")
    check("3 charts of another version: exit 2, every order not measured", rc == 2 and "is not version 0.0.1" in out
          and nothing_measured(out, two), out[:300])
    rc, out, err = run(two, expect_sha="0" * 64)
    check("3 another bundle: exit 2, every order not measured", rc == 2 and "not the one this run was made for" in out
          and nothing_measured(out, two), out[:300])

    # The version an order is read at: the API server's first choice, v0-0-0, does not know componentValues.
    wide = order("wide", dict(refused[4]["spec"]), version="v0-0-1")
    rc, out, err = run([wide], served=["v0-0-0", "v0-0-1"], unknown={"v0-0-0": ["componentValues"]})
    check("3 an order is read at its label's version, not at one that hides its fields", rc == 0
          and "fixtures/wide read at v0-0-1" in out and "fixtures/wide openstack refused:" in out, out[-500:])
    for name, o, said in (("without a version label", order("x", {}, version=""), "has no krateo.io/composition-version"),
                          ("with a label that is no version", order("x", {}, version="V 1"), "is not a version"),
                          ("of a version that is not served", order("x", {}, version="v9-9-9"), "is not served")):
        rc, out, err = run([o] + refused[4:5])
        check("3 an order %s is not measured, the others are" % name, rc == 2 and "fixtures/x not measured: " in out
              and said in out and summed(out, 2, 0, 1, 1), out[-500:])

    # What cannot be read, and namespaces without orders.
    some = [order("a", {}, ns="team-a")]
    rc, out, err = run(some, namespaces=("team-a", "team-b"))
    check("3 a namespace without an order is said, exit 2", rc == 2 and "namespace team-a: 1 orders" in out
          and "namespace team-b: no order: nothing was checked there" in out, out[-600:])
    rc, out, err = run(some, "--allow-empty", namespaces=("team-a", "team-b"))
    check("3 a namespace without an order with --allow-empty: exit 0, still said", rc == 0
          and "namespace team-b: no order" in out, out[-600:])
    rc, out, err = run(some, namespaces=("team-a", "team-b"), forbidden=["team-b"])
    check("3 a missing right is exit 2, no order listed", rc == 2 and "in namespace team-b: forbidden" in out
          and "not measured: every order (they could not be listed)" in out and "renders" not in out, out[-400:])
    rc, out, err = run(some, namespaces=("team-a",), garbage=["team-a"])
    check("3 a list of orders that does not parse is exit 2", rc == 2 and "does not parse" in out, out[-400:])
    rc, out, err = run([order("a b" + PLANT_V, {})])
    check("3 an order whose name no object can have is exit 2, the name not shown", rc == 2 and clean(out, err)
          and "no namespace or name" in out, out[-400:])

    # The platform's settings.
    rc, out, err = run(refused[5:6], "--platform-settings", "read", settings={"registries": "registry.invalid/\n"})
    check("3 a registry the platform's settings list is allowed", rc == 0 and "fixtures/registry openstack renders" in out
          and "settings krateo-system/openstack-platform-limits read" in out and clean(out, err), out[-600:])
    rc, out, err = run(refused[3:4], "--platform-settings", "read", settings={"fields": "pod.security_context\n"})
    rule = "pod.security_context"
    check("3 a field the platform's settings list is allowed", rc == 0 and "[%s]" % rule not in out, out[-600:])
    rc, out, err = run(refused[3:4], "--platform-settings", "read", settings={"fields": "other\n"})
    check("3 a field they do not list is refused", rc == 0 and "[%s]" % rule in out, out[-600:])
    rc, out, err = run(refused[3:4], "--platform-settings", "read", settings="forbidden")
    check("3 settings that cannot be read: exit 2, every order not measured", rc == 2 and "platform's settings" in out
          and nothing_measured(out, refused[3:4]), out[-600:])

    # A check that ends without its last line, as with a full work directory: a python3 that only says this much.
    for name, script in (("nothing", "exit 1"), ("some lines", "echo 'team-a/a openstack renders'; exit 0")):
        d = tempfile.mkdtemp(dir=tmp)
        open(os.path.join(d, "python3"), "w").write("#!/bin/sh\n%s\n" % script)
        os.chmod(os.path.join(d, "python3"), 0o755)
        rc, out, err = run(some, namespaces=("team-a",), path=d + os.pathsep + fake_path)
        check("3 a check that ended early after %s: exit 2, and the result says so" % name, rc == 2
              and out.splitlines()[-1].startswith("tool error: the check ended early"), out)
    # A result cut off while it is written (no space, no memory): a python3 that writes these bytes and ends so.
    INC = "INCOMPLETE: not every order was measured"
    head = "check-orders-render: run validate1; charts x; bundle sha256 y; helm v3.22.2; z"
    start = [head, "control: passed", "namespace fixtures: 2 orders", "fixtures/a read at v0-0-0",
             "fixtures/a openstack renders", "fixtures/a keystone renders"]
    all_orders = start + ["fixtures/b read at v0-0-0", "fixtures/b openstack renders"]
    closing = ["note: \"renders\" means helm renders the charts.", "summary: 2 orders, 2 render, 0 refused, 0 not measured"]

    def lines_of(x):
        return "".join(y + "\n" for y in x)

    def stub(text, end):
        open(os.path.join(tmp, "stub.txt"), "w").write(text)
        open(os.path.join(d, "python3"), "w").write("#!/bin/sh\ncat '%s'\n%s\n" % (os.path.join(tmp, "stub.txt"), end))
        return run(some, namespaces=("team-a",), path=d + os.pathsep + fake_path)
    rc, out, err = stub(lines_of(all_orders + closing), "exit 0")
    check("3 the whole result of that python3 is left as it is", rc == 0 and out == lines_of(all_orders + closing), out)
    for name, text, end in (
            ("in the middle of an order, the process killed", lines_of(start[:-1]) + "fixtures/a keysto", "kill -9 $$"),
            ("in the middle of an order, after a whole line", lines_of(start[:-1]), "exit 1"),
            ("in the middle of an order, exit 0", lines_of(start[:-1]) + "fixtures/a keysto", "exit 0"),
            ("after the last order, before the closing line", lines_of(all_orders), "exit 1"),
            ("after the last order, before the closing line, exit 0", lines_of(all_orders), "exit 0"),
            ("in the middle of the closing line", lines_of(all_orders + closing[:1]) + "summary: 2 orders, 2 ren", "exit 0"),
            ("by a write error the check caught", lines_of(start[:-1] + [
                "tool error: OSError", "fixtures/b not measured", "summary: 2 orders, 0 render, 0 refused, 2 not measured"]),
             "exit 2")):
        rc, out, err = stub(text, end)
        check("3 a result cut off %s: INCOMPLETE first, exit 2, no order line, no closing sentence" % name,
              rc == 2 and out.splitlines()[:2] == [INC, head] and not any(
                  x.startswith(("fixtures/", "note:", "summary:")) for x in out.splitlines())
              and out.splitlines()[-1].startswith("tool error: the check ended early"), out)
    rc, out, err = stub("check-orders-ren", "exit 1")
    check("3 a result cut off in its first line: INCOMPLETE, nothing of the cut line", rc == 2
          and out.splitlines()[0] == INC and "check-orders-ren\n" not in out and len(out.splitlines()) == 2, out)
    open(os.path.join(d, "python3"), "w").write("#!/bin/sh\necho 'summary: 1 orders'; echo %s >&2; exit 0\n" % PLANT_V)
    rc, out, err = run(some, namespaces=("team-a",), path=d + os.pathsep + fake_path)
    check("3 text on the check's stderr: exit 2, said, not shown", rc == 2 and "wrote to stderr (withheld)" in out
          and clean(out, err) and clean(logs[-1], ""), out)
    rc, out, err = run(some, namespaces=("team-a",), hold="1")
    check("3 a result nobody fetches is exit 2", rc == 2 and "nobody fetched" in logs[-1], logs[-1])
    check("3 the container's log names no namespace and no order", all("fixtures" not in x and "team-" not in x and
                                                                      clean(x, "") for x in logs))
    r = subprocess.run([real_helm, "version", "--short"], capture_output=True, text=True)
    print("NOTE the renders above were helm %s's; the Job takes only %s" % (r.stdout.strip(), cor.HELM_PIN))

    # ---- 4. manifests.py ---------------------------------------------------------------------------------------------
    mp = os.path.join(HERE, "manifests.py")
    RUN = "run00001"
    NAME = "check-orders-render-" + RUN

    def made(*over, **drop):
        opts = {"--run-id": RUN, "--version": VERSION, "--bundle": bundle, "--api-server": "10.0.0.1:6443"}
        opts.update({k: v for k, v in zip(over[::2], over[1::2])})
        opts = {k: v for k, v in opts.items() if k not in drop.get("without", ())}
        return [sys.executable, mp] + [x for k, v in opts.items() for x in ((k, v) if v is not None else (k,))]
    base = made() + ["--orders-namespace", "team-a", "--orders-namespace", "team-b"]
    r = subprocess.run(base, capture_output=True, text=True)
    check("4 without a digest nothing is printed", r.returncode != 0 and r.stdout == "", r.stdout[:200])
    digest, helm_digest = "sha256:" + "0" * 64, "sha256:" + "1" * 64
    one = [subprocess.run(base + x, capture_output=True, text=True)
           for x in (["--image-digest", digest], ["--helm-image-digest", helm_digest])]
    check("4 with only one of the two digests nothing is printed",
          all(r.returncode != 0 and r.stdout == "" for r in one), [r.stdout[:200] for r in one])
    one = [subprocess.run(base + ["--image-digest", a, "--helm-image-digest", b], capture_output=True, text=True)
           for a, b in (("sha256:PLACEHOLDER", helm_digest), (digest, "sha256:PLACEHOLDER"))]
    check("4 a placeholder digest is refused, for either image",
          all(r.returncode != 0 and r.stdout == "" for r in one), [r.stdout[:200] for r in one])
    digests = ["--image-digest", digest, "--helm-image-digest", helm_digest]
    for name, cmd in (
            ("an --orders-namespace given twice", base + digests + ["--orders-namespace", "team-a"]),
            ("the run's own namespace as an --orders-namespace", base + digests + ["--orders-namespace", NAME]),
            ("a bundle of another version", made("--version", "0.0.1") + ["--orders-namespace", "team-a"] + digests),
            ("no --version", made(without=("--version",)) + ["--orders-namespace", "team-a"] + digests),
            ("an --api-server without a port", made("--api-server", "10.0.0.1") + ["--orders-namespace", "team-a"]
             + digests),
            ("an --api-server that is a name", made("--api-server", "api.invalid:443") + ["--orders-namespace", "team-a"]
             + digests),
            ("a run id of other signs", made("--run-id", "Run_1234") + ["--orders-namespace", "team-a"] + digests)):
        r = subprocess.run(cmd, capture_output=True, text=True)
        check("4 refused: " + name, r.returncode == 2 and r.stdout == "" and "Traceback" not in r.stderr, r.stderr[-200:])
    r = subprocess.run(made() + ["--print-namespace"], capture_output=True, text=True)
    nsobj = json.loads(r.stdout) if r.returncode == 0 else {"metadata": {"labels": {}}}
    check("4 the run's namespace: its name and label carry the run id, restricted pods only",
          nsobj["metadata"].get("name") == NAME and nsobj["metadata"]["labels"].get("app.kubernetes.io/instance") == NAME
          and nsobj["metadata"]["labels"].get("pod-security.kubernetes.io/enforce") == "restricted", nsobj)
    r = subprocess.run(base + digests, capture_output=True, text=True)
    objs = json.loads(r.stdout)["items"] if r.returncode == 0 else []
    kinds = [o["kind"] for o in objs]
    check("4 manifests.py prints the objects with both digests", r.returncode == 0 and "Job" in kinds, r.stderr[-300:])
    check("4 the run id is in every object's name and label", objs and all(
        o["metadata"]["name"].startswith(NAME) and o["metadata"]["labels"]["app.kubernetes.io/instance"] == NAME
        for o in objs), [o["metadata"]["name"] for o in objs])
    check("4 everything but the rights in the orders' namespaces is in the run's namespace", {
        o["metadata"]["namespace"] for o in objs if o["kind"] not in ("Role", "RoleBinding")} == {NAME})
    roles = [o for o in objs if o["kind"] in ("Role", "ClusterRole")]
    check("4 no ClusterRole or ClusterRoleBinding", not {"ClusterRole", "ClusterRoleBinding"} & set(kinds), kinds)
    check("4 a Role per orders namespace, list on openstacks only",
          sorted(o["metadata"]["namespace"] for o in roles) == ["team-a", "team-b"]
          and all(o["rules"] == [{"apiGroups": ["composition.krateo.io"], "resources": ["openstacks"],
                                  "verbs": ["list"]}] for o in roles), roles)
    check("4 a RoleBinding per orders namespace to the Job's ServiceAccount",
          sorted((o["metadata"]["namespace"], o["subjects"][0]["namespace"]) for o in objs if o["kind"] ==
                 "RoleBinding") == [("team-a", NAME), ("team-b", NAME)])
    np_ = [o for o in objs if o["kind"] == "NetworkPolicy"]
    check("4 the NetworkPolicy: no ingress, egress only to the API server",
          len(np_) == 1 and np_[0]["spec"]["ingress"] == [] and np_[0]["spec"]["policyTypes"] == ["Ingress", "Egress"]
          and np_[0]["spec"]["egress"] == [{"to": [{"ipBlock": {"cidr": "10.0.0.1/32"}}],
                                            "ports": [{"protocol": "TCP", "port": 6443}]}]
          and np_[0]["spec"]["podSelector"]["matchLabels"].get("app.kubernetes.io/instance") == NAME, np_)
    r = subprocess.run(base + digests + ["--cilium"], capture_output=True, text=True)
    cnp = [o for o in json.loads(r.stdout)["items"] if o["kind"] == "CiliumNetworkPolicy"] if r.returncode == 0 else []
    check("4 --cilium adds egress to the API server's entity only, at its port", "CiliumNetworkPolicy" not in kinds
          and len(cnp) == 1 and cnp[0]["spec"] == {"endpointSelector": {"matchLabels": cnp[0]["metadata"]["labels"]},
                                                   "egress": [{"toEntities": ["kube-apiserver"], "toPorts": [
                                                       {"ports": [{"port": "6443", "protocol": "TCP"}]}]}]}, cnp)
    job = [o for o in objs if o["kind"] == "Job"][0] if "Job" in kinds else {"spec": {"template": {"spec": {}}}}
    ps = job["spec"]["template"]["spec"]
    c0 = (ps.get("containers") or [{}])[0]
    sc = c0.get("securityContext") or {}
    check("4 the container: read-only root, no escalation, every capability dropped, non-root",
          sc.get("readOnlyRootFilesystem") is True and sc.get("allowPrivilegeEscalation") is False
          and sc.get("capabilities") == {"drop": ["ALL"]} and sc.get("runAsNonRoot") is True
          and (ps.get("securityContext") or {}).get("runAsNonRoot") is True, sc)
    psc = ps.get("securityContext") or {}
    check("4 the pod: user and group 65534, the runtime's seccomp profile, no service links",
          psc.get("runAsUser") == 65534 and psc.get("runAsGroup") == 65534
          and psc.get("seccompProfile") == {"type": "RuntimeDefault"} and ps.get("enableServiceLinks") is False, psc)
    check("4 the image is pinned by digest", c0.get("image") == "docker.io/alpine/k8s:1.37.4@" + digest,
          c0.get("image"))
    i0 = (ps.get("initContainers") or [{}])[0]
    check("4 one init container, helm's image, pinned by digest", len(ps.get("initContainers") or []) == 1
          and i0.get("image") == "docker.io/alpine/helm:3.22.2@" + helm_digest, i0.get("image"))
    check("4 both containers have the same security context", sc and i0.get("securityContext") == sc,
          i0.get("securityContext"))
    token = [v for v in ps.get("volumes") or [] if "projected" in v]
    check("4 the token is mounted in the check's container only",
          ps.get("automountServiceAccountToken") is False
          and [o.get("automountServiceAccountToken") for o in objs if o["kind"] == "ServiceAccount"] == [False]
          and len(token) == 1 and token[0]["name"] in [m["name"] for m in c0.get("volumeMounts") or []]
          and token[0]["name"] not in [m["name"] for m in i0.get("volumeMounts") or []], token)
    check("4 the images are pulled only when absent",
          [c.get("imagePullPolicy") for c in (c0, i0)] == ["IfNotPresent"] * 2)
    env = {e["name"]: e["value"] for e in c0.get("env") or []}
    check("4 the check finds the init container's helm first, read-only, in memory",
          env.get("PATH", "").split(":")[0] == "/helm"
          and {"name": "helm", "mountPath": "/helm", "readOnly": True} in (c0.get("volumeMounts") or [])
          and i0.get("volumeMounts") == [{"name": "helm", "mountPath": "/helm"}]
          and {"name": "helm", "emptyDir": {"medium": "Memory", "sizeLimit": "128Mi"}} in (ps.get("volumes") or []), env)
    check("4 the work dir is a memory-backed emptyDir",
          {"name": "work", "emptyDir": {"medium": "Memory", "sizeLimit": "768Mi"}} in (ps.get("volumes") or []))
    check("4 a deadline, a TTL, no retry",
          job["spec"].get("activeDeadlineSeconds") and job["spec"].get("ttlSecondsAfterFinished")
          and job["spec"].get("backoffLimit") == 0, job["spec"])
    parts = [o for o in objs if o["kind"] == "ConfigMap" and "-bundle-" in o["metadata"]["name"]
             and "binaryData" in o]
    blob = b"".join(base64.b64decode(o["binaryData"]["part"]) for o in sorted(parts, key=lambda o: o["metadata"][
        "name"]))
    idx = [o for o in objs if o["kind"] == "ConfigMap" and o["metadata"]["name"].endswith("-bundle-index")]
    check("4 the bundle's parts add up to it and its index",
          blob == open(bundle, "rb").read() and idx and idx[0]["data"]["sha256"] == hashlib.sha256(blob).hexdigest())
    check("4 every ConfigMap fits (under 1 MiB of data)",
          all(len(json.dumps(o.get("data") or {})) + sum(len(base64.b64decode(v)) for v in (o.get("binaryData") or
                                                                                            {}).values()) < 1024 * 1024
              for o in objs if o["kind"] == "ConfigMap"))
    check("4 the Job's arguments: the run, the bundle's sha256, the charts' version, namespaces",
          c0.get("args") == ["--run-id", RUN, "--bundle-parts", "/bundle", "--expect-bundle-sha256", SHA,
                             "--expect-version", VERSION, "--platform-settings", "skip", "--jobs", "2",
                             "--namespace", "team-a", "--namespace", "team-b"], c0.get("args"))
    check("4 the scripts' ConfigMap holds what the Job runs", [sorted(o["data"]) for o in objs if o["kind"] == "ConfigMap"
          and o["metadata"]["name"].endswith("-scripts")] == [["check_orders_render.py", "job.sh"]]
          and c0.get("command") == ["bash", "/scripts/job.sh"])
    r = subprocess.run(base + digests + ["--platform-settings", "read"], capture_output=True, text=True)
    extra = [o for o in json.loads(r.stdout)["items"] if o["kind"] == "Role"
             and o["metadata"]["namespace"] == "krateo-system"] if r.returncode == 0 else []
    check("4 --platform-settings read adds get on that one ConfigMap, by name",
          len(extra) == 1 and extra[0]["rules"] == [{"apiGroups": [""], "resources": ["configmaps"],
                                                     "resourceNames": ["openstack-platform-limits"],
                                                     "verbs": ["get"]}], extra)

    # ---- 5. and 6. wait.sh and the wrapper, on a stand-in cluster ----------------------------------------------------
    cl = os.path.join(tmp, "cluster")
    os.makedirs(os.path.join(cl, "bin"))
    open(os.path.join(cl, "bin", "kubectl"), "w").write("""#!%s -I
import hashlib, json, os, signal, sys, time
D = %r
S = json.load(open(D + "/mode.json"))
objs = json.load(open(D + "/objects.json"))
a, ns = [], ""
it = iter(sys.argv[1:])
sel = ""
for x in it:
    if x == "--context": assert next(it) == "kind-made-up"
    elif x.startswith("--request-timeout"): pass
    elif x == "-n": ns = next(it)
    elif x == "-l": sel = next(it)
    else: a.append(x)
open(D + "/log", "a").write(" ".join(sys.argv[1:]) + "\\n")
def save(): json.dump(objs, open(D + "/objects.json", "w"))
def said(o): return o["kind"].lower() + "/" + o["metadata"]["name"]
def match(o): return not sel or o["metadata"].get("labels", {}).get(sel.split("=")[0]) == sel.split("=")[1]
def err(m): sys.stderr.write(m + "\\n"); sys.exit(1)
run = [o["metadata"]["name"] for o in objs if o["kind"] == "Job"]
if a[0] == "create":
    new = json.load(open(a[a.index("-f") + 1])); new = new.get("items", [new])
    dry = "--dry-run=server" in a
    if S.get("refuse") and new[0]["kind"] != "Namespace" and dry: err("denied")
    if S.get("create_fails") and new[0]["kind"] != "Namespace" and not dry:
        objs += new[:3]; save(); err("boom")
    if not dry:
        objs += new
        if new[0]["kind"] == "Namespace":
            n = new[0]["metadata"]["name"]
            # What Kubernetes makes itself in a new namespace.
            objs += [{"kind": "ServiceAccount", "metadata": {"name": "default", "namespace": n}},
                     {"kind": "ConfigMap", "metadata": {"name": "kube-root-ca.crt", "namespace": n}}]
            if S.get("intruder"): objs.append({"kind": "RoleBinding", "metadata": {"name": "intruder", "namespace": n}})
        for o in new:
            if o["kind"] == "Job":
                m = o["metadata"]; m["uid"] = "uid-of-the-job"
                objs.append({"kind": "Pod", "metadata": {"name": m["name"] + "-abcde", "namespace": m["namespace"],
                             "labels": m["labels"], "ownerReferences": [{"kind": "Job", "uid": m["uid"]}]}})
                if S.get("late"):                  # something else, after the first look
                    x = json.loads(json.dumps(S["late"])); x["metadata"]["namespace"] = m["namespace"]; objs.append(x)
        save()
elif a[0] == "delete":
    if S.get("stuck"): err("timed out")
    kinds = a[1]
    def goes(o):
        if a[1] == "job": return o["kind"] == "Job"
        k = {"Namespace": "namespaces", "Role": "roles.", "RoleBinding": "rolebindings."}.get(o["kind"], "?")
        return k in kinds and match(o) and (not ns or o["metadata"].get("namespace") == ns)
    gone = {o["metadata"]["name"] for o in objs if o["kind"] == "Namespace" and goes(o)}
    objs = [o for o in objs if not goes(o) and o["metadata"].get("namespace") not in gone]; save()
elif a[0] == "exec":
    if not run or S.get("silent"): sys.exit(1)
    if S.get("hang"): time.sleep(1); sys.exit(1)
    first = "check-orders-render: run %%s; charts %%s; bundle sha256 %%s; helm v3.22.2; x\\n"
    if S.get("incomplete"):
        S["rc"] = 2
        S["text"] = "INCOMPLETE: not every order was measured\\n" + first %% (run[0].rsplit("-", 1)[1], "0.0.0-local",
            %r) + "team-a/x openstack renders\\ntool error: the check ended early\\n"
    text = S["text"] if "text" in S else first %% (S.get("run", run[0].rsplit("-", 1)[1]), S.get("version", "0.0.0-local"),
        S.get("sha", %r)) + "team-a/x openstack renders\\nsummary: 1 orders, 1 render, 0 refused, 0 not measured\\n"
    if a[-1].endswith("/exit"): print(S.get("rc", 0), hashlib.sha256(text.encode()).hexdigest())
    elif a[-1].endswith("/output"): sys.stdout.write(text[:S.get("cut")])
    elif a[-1].endswith("/fetched"): open(D + "/fetched", "w").close()
elif a[0] == "get" and a[1] == "job" and "jsonpath={.metadata.uid}" in a:
    print("".join(o["metadata"].get("uid", "") for o in objs if o["kind"] == "Job"), end="")
elif a[0] == "get" and a[1] == "job":
    if S.get("no_api"): err("refused")
    if run: print("job " + S.get("ended", ""), end="")
elif a[0] == "get" and a[1] == "pod": print(S.get("waiting", ""), end="")
elif a[0] == "get" and a[1] == "openstacks.composition.krateo.io": print(S.get("table", "team-a x 1d"))
elif a[0] == "get" and a[1] == "crd": print("crd/x" if S.get("cilium") else "", end="")
elif a[0] == "get" and a[1].startswith("endpointslices"):
    print(json.dumps({"items": [{"ports": [{"port": 6443}], "endpoints": [{"addresses": ["10.0.0.1"]}]}]}))
elif a[0] == "get" and a[1] == "namespace":
    if S.get("exists"): print("namespace/x")
elif a[0] == "get" and a[1] == "namespaces": [print(said(o)) for o in objs if o["kind"] == "Namespace" and match(o)]
elif a[0] == "get":
    if S.get("blind") and "-A" in a: err("forbidden")
    got = [o for o in objs if o["kind"] != "Namespace" and match(o) and (not ns or o["metadata"].get("namespace") == ns)]
    if a[1].startswith("serviceaccounts,secrets,"):           # the wrapper's look into the run's namespace
        if open(D + "/log").read().count("get serviceaccounts,secrets,") == S.get("look_fails"): err("forbidden")
        for o in got:
            by = (o["metadata"].get("ownerReferences") or [{}])[0]
            print("\\t".join((o["kind"], o["metadata"]["name"], o["metadata"].get("uid", ""), by.get("kind", ""),
                             by.get("uid", ""))))
    else: [print(said(o)) for o in got]
else: err("unknown " + " ".join(a))
""" % (sys.executable, cl, SHA, SHA))
    os.chmod(os.path.join(cl, "bin", "kubectl"), 0o755)
    cl_env = dict(os.environ, PATH=os.path.join(cl, "bin") + os.pathsep + os.environ["PATH"], CHECK_ORDERS_POLL_SECONDS="0.2",
                  CHECK_ORDERS_CLEAN_TRIES="3")

    def cluster(mode, objects=()):
        json.dump(mode, open(os.path.join(cl, "mode.json"), "w"))
        json.dump(list(objects), open(os.path.join(cl, "objects.json"), "w"))
        for f in ("log", "fetched"):
            if os.path.exists(os.path.join(cl, f)):
                os.unlink(os.path.join(cl, f))

    def waited(mode, job=True, limit="5"):
        cluster(mode, [{"kind": "Job", "metadata": {"name": NAME, "namespace": NAME}}] if job else [])
        r = subprocess.run(["bash", os.path.join(HERE, "wait.sh"), "--context", "kind-made-up", "--run-id", RUN,
                            "--version", VERSION, "--bundle-sha256", SHA, "--timeout-seconds", limit],
                           capture_output=True, text=True, env=cl_env)
        return r.returncode, r.stdout

    rc, out = waited({})
    check("5 this run's result is printed, exit 0, and the container is told", rc == 0 and "renders" in out
          and os.path.exists(os.path.join(cl, "fetched")), out)
    rc, out = waited({"rc": 2})
    check("5 a result of an incomplete check is printed, exit 2", rc == 2 and "renders" in out, out)
    rc, out = waited({"rc": 2, "text": "not measured: helm v0.0.0, the check needs v3.22.2\nteam-a/x not measured\n"})
    check("5 a check that stopped before its first line: its words, exit 2", rc == 2 and out.startswith(
        "not measured: helm"), out)
    for name, mode in (("another run", {"run": "old00001"}), ("another version", {"version": "0.0.1"}),
                       ("another bundle", {"sha": "0" * 64}), ("no first line", {"text": "team-a/x openstack renders\n"})):
        rc, out = waited(mode)
        check("5 the result of %s is not taken for this run's: exit 2" % name, rc == 2 and out.startswith("not measured: ")
              and "renders" not in out, out)
    for name, mode, job, limit, said in (
            ("no Job", {}, False, "5", "there is no Job"),
            ("a Job past its deadline", {"silent": 1, "ended": "Failed=DeadlineExceeded "}, True, "5", "DeadlineExceeded"),
            ("a Job that does not end", {"silent": 1}, True, "1", "did not finish in 1 s"),
            ("an API server that does not answer", {"no_api": 1, "silent": 1}, True, "60", "cannot be read"),
            ("a result cut off on the way", {"cut": 60}, True, "60", "cannot be read whole")):
        rc, out = waited(mode, job, limit)
        check("5 %s: not measured, exit 2" % name, rc == 2 and out.startswith("not measured: ") and said in out
              and "renders" not in out, out)
    rc, out = waited({"silent": 1, "waiting": "helm \ncheck ErrImagePull\n"})
    check("5 a failed pull: not measured, exit 2, the Job deleted", rc == 2 and "container check cannot start" in out
          and json.load(open(os.path.join(cl, "objects.json"))) == [], out)

    INC = "INCOMPLETE: not every order was measured"
    for name, run_id in (("", RUN), (" whose first line is of another run", "old00001")):
        rc, out = waited({"rc": 2, "text": "%s\ncheck-orders-render: run %s; charts %s; bundle sha256 %s; helm v3.22.2; x\n"
                          "team-a/x openstack renders\ntool error: the check ended early\n" % (INC, run_id, VERSION, SHA)})
        check("5 an incomplete result%s: INCOMPLETE first, no order line, exit 2" % name, rc == 2
              and out.splitlines()[0] == INC and "renders" not in out and "old00001" not in out
              and "tool error: the check ended early" in out, out)

    outs = os.path.join(tmp, "outs")
    os.makedirs(outs)

    def wrapped(mode, *extra, objects=(), abort=None, tool=TOOL):
        """(exit, terminal, result file, kubectl calls, objects left) of the wrapper."""
        cluster(mode, objects)
        f = os.path.join(outs, "%d.txt" % len(os.listdir(outs)))
        p = subprocess.Popen(["bash", tool, "--context", "kind-made-up", "--orders-namespace", "team-a", "--bundle", bundle,
                              "--version", VERSION, "--out", f] + digests + list(extra), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, env=cl_env,
                             # A background job inherits these ignored, and bash cannot trap what it got ignored.
                             preexec_fn=lambda: [signal.signal(s, signal.SIG_DFL) for s in (signal.SIGINT, signal.SIGHUP)])
        if abort:
            for _ in range(300):
                if os.path.exists(os.path.join(cl, "log")) and " exec " in open(os.path.join(cl, "log")).read():
                    break
                time.sleep(0.1)
            p.send_signal(abort)
        said = p.communicate(timeout=120)[0]
        calls = open(os.path.join(cl, "log")).read().splitlines() if os.path.exists(os.path.join(cl, "log")) else []
        return p.returncode, said, (open(f).read() if os.path.exists(f) else ""), calls, json.load(
            open(os.path.join(cl, "objects.json")))

    foreign = [{"kind": "Role", "metadata": {"name": "theirs", "namespace": "team-a"}}]
    rc, said, res, calls, left = wrapped({}, objects=foreign)
    writes = [c.split("--request-timeout=60s ")[-1].split(" -f")[0] for c in calls if " create " in c]
    check("6 the wrapper: exit 0, the lines in the file", rc == 0 and "team-a/x openstack renders" in res, said + res)
    check("6 it asks the API server to check before it creates, the namespace first",
          writes == ["create --dry-run=server", "create", "create --dry-run=server", "create"], writes)
    check("6 it deletes what it made and nothing else", left == foreign and "nothing is left" in said, left)
    check("6 the terminal names no namespace and no order", "team-a" not in said and "summary: 1 orders" in said, said)
    check("6 the result file is readable by its owner only", os.stat(os.path.join(outs, "0.txt")).st_mode & 0o77 == 0)
    r = subprocess.run(["bash", TOOL, "--context", "kind-made-up", "--orders-namespace", "team-a", "--bundle", bundle,
                        "--version", VERSION, "--out", os.path.join(outs, "0.txt")] + digests, capture_output=True, text=True,
                       env=cl_env)
    check("6 it does not write over a file", r.returncode == 2 and "must be a new file" in r.stderr, r.stderr)
    rc, said, res, calls, left = wrapped({"table": "team-a x 1d\nteam-z y 1d\nteam-z w 1d"})
    check("6 a forgotten namespace: refused before anything is made, named in the file only", rc == 2 and "team-z" not in said
          and "NOT CHECKED: namespace team-z has 2 orders and was not given" in res
          and not any(" create " in c for c in calls), said + res)
    rc, said, res, calls, left = wrapped({"table": "team-a x 1d\nteam-z y 1d"}, "--partial")
    check("6 --partial checks the others and still says it", rc == 0 and "NOT CHECKED: namespace team-z has 1 orders" in res
          and "1 namespaces with orders were NOT checked" in said and "renders" in res, said + res)
    rc, said, res, calls, left = wrapped({"exists": 1})
    check("6 a namespace of the run's name that exists: refused, untouched", rc == 2 and "exists already" in said
          and not any(" create " in c or " delete " in c for c in calls), said)
    rc, said, res, calls, left = wrapped({"intruder": 1})
    check("6 something else in the run's new namespace: refused, deleted", rc == 2 and "something else put objects" in said
          and left == [] and len([c for c in calls if " create " in c]) == 2, [said, left])
    # The second look, before the result is taken.
    looks = [c for c in wrapped({})[3] if " get serviceaccounts,secrets," in c]
    check("6 it looks into the run's namespace twice, and what Kubernetes and the Job made there does not stop it",
          len(looks) == 2 and all(x in looks[0] for x in ("rolebindings.", "pods", "configmaps", "jobs.batch")), looks)
    for kind, obj, extra in (
            ("a RoleBinding", "theirs", {}), ("a Role", "theirs", {}), ("a ServiceAccount", "theirs", {}),
            ("a ConfigMap", "theirs", {}), ("a Secret", "theirs", {}), ("a NetworkPolicy", "theirs", {}),
            ("a Pod", "theirs", {}), ("a Pod", "like-the-job-s", {"ownerReferences": [{"kind": "Job", "uid": "another"}]})):
        k = kind.split(" ")[1]
        rc, said, res, calls, left = wrapped({"late": {"kind": k, "metadata": dict({"name": obj}, **extra)}})
        check("6 %s%s added after the first look: exit 2, the result is not taken, all deleted" % (
                  kind, " of another Job" if extra else ""),
              rc == 2 and "so the result is not taken" in said and "%s/%s" % (k, obj) in res and "renders" not in res
              and left == [] and len([c for c in calls if " create " in c]) == 4, [said, res, left])
    rc, said, res, calls, left = wrapped({"look_fails": 2})
    check("6 a second look that cannot be made: exit 2, the result is not taken", rc == 2 and "cannot be read again" in said
          and "renders" not in res and left == [], [said, res])
    rc, said, res, calls, left = wrapped({"silent": 1, "waiting": "check ErrImagePull\n"})
    check("6 a Job that wait.sh deleted: its pod is still the run's, the reason stays the failed pull", rc == 2
          and "container check cannot start" in res and "something else" not in said + res, [said, res])

    # A result that is not whole, as the wrapper writes it.
    rc, said, res, calls, left = wrapped({"incomplete": 1, "table": "team-a x 1d\nteam-z y 1d"}, "--partial")
    check("6 an incomplete result: INCOMPLETE first in the file and said, no order line, exit 2", rc == 2
          and res.splitlines()[0] == INC and INC in said and "renders" not in res and "NOT CHECKED" in res, [said, res])
    broken = os.path.join(tmp, "broken")
    shutil.copytree(HERE, os.path.join(broken, "check-orders-render"))
    shutil.copy(TOOL, broken)
    open(os.path.join(broken, "check-orders-render", "wait.sh"), "w").write(
        "printf 'x\\nteam-a/x openstack renders\\nteam-a/x keyst'\nexit 1\n")
    rc, said, res, calls, left = wrapped({}, tool=os.path.join(broken, os.path.basename(TOOL)))
    check("6 a result that could be written only in part: INCOMPLETE, nothing of it in the file, exit 2", rc == 2
          and res.splitlines()[0] == INC and INC in said and "renders" not in res and left == [], [said, res])

    rc, said, res, calls, left = wrapped({"refuse": 1})
    check("6 an object the API server refuses: nothing else is created, the namespace is deleted", rc == 2 and left == []
          and "refuses an object" in said and len([c for c in calls if " create " in c]) == 3, [said, left])
    rc, said, res, calls, left = wrapped({"create_fails": 1})
    check("6 a create that fails half-way: what it made is deleted", rc == 2 and left == [], [said, left])
    rc, said, res, calls, left = wrapped({"rc": 2})
    check("6 an incomplete check is exit 2, everything deleted", rc == 2 and left == [], [said, left])
    for sig, want in ((signal.SIGTERM, 143), (signal.SIGHUP, 129), (signal.SIGINT, 130)):
        rc, said, res, calls, left = wrapped({"hang": 1}, abort=sig)
        check("6 %s while it waits: everything is deleted" % signal.Signals(sig).name, rc == want and left == []
              and "nothing is left" in said, [rc, said, left])
    rc, said, res, calls, left = wrapped({"stuck": 1})
    check("6 a deletion that fails is exit 2 and loud, never \"nothing is left\"", rc == 2 and "CLEAN-UP FAILED" in said
          and "clean-up FAILED: left with the label" in res and "nothing is left" not in said, [said, res])
    rc, said, res, calls, left = wrapped({"blind": 1})
    check("6 a clean-up that cannot be read is not called clean", rc == 2 and "clean-up NOT proven" in res
          and "nothing is left" not in said, [said, res])
    rc, said, res, calls, left = wrapped({"cilium": 1})
    check("6 on a cluster with Cilium its policy is added, read and deleted", rc == 0 and left == []
          and any("ciliumnetworkpolicies" in c and " -A " in c for c in calls), [said, left])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("%d failed" % len(failures) if failures else "all passed")
sys.exit(1 if failures else 0)
