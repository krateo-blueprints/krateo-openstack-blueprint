#!/usr/bin/env python3
"""The instance publishes its console's address as status.url, with the button text as status.urlLabel.

    hack/validate-console-link.py [repo-root]

blueprints/openstack/compositiondefinition.yaml has one statusDataTemplate entry each for `url` and `urlLabel`. Their jq is
EXECUTED (jq binary), as the entries are in core-provider, over a Composition's spec and status:

  nothing set / console.url empty / a spec older than `console`   url null, urlLabel null
  console.url set                                                url is it, urlLabel the label (default "Open the console")
  publicEndpoints on + baseDomain + Horizon managed              url https://horizon.<baseDomain>, the host being the one
                                                                 publicEndpointRoutes gives horizon's dashboard
  publicEndpoints on, public Skyline and no Horizon              url https://skyline.<baseDomain>, projectId ignored
  publicEndpoints on, neither or a Skyline not public / no baseDomain / off   null
  both set                                                       the explicit url wins
  ... + console.projectId, publicEndpoints + Horizon             https://horizon.<baseDomain>/auth/switch/<projectId>/
  ... + console.projectId and console.url                        the explicit url, projectId ignored
  console.projectId without publicEndpoints / Horizon            null
  urlLabel                                                       null exactly when url is null

Never `empty`: null clears the field, `empty` produces no output and leaves the old value behind, so an expression containing
the word, or one that yields no output, fails. No example.com address may be a default (values.yaml, the schema, the
expressions): a placeholder that reaches status would be shown as a working console. The `horizons` resource name is the
plural of the Horizon component's kind in values.yaml. The defaults must satisfy the schema, and the schema must refuse a
url with spaces, braces or user:password@.

The release asset (#537): other charts copy the two entries from the release file compositiondefinition-openstack.yaml. The
assets are staged with hack/stage-release-assets.sh, as release-tag.yaml does; that file must be there, directly in the
staged directory, with both entries, their expressions byte-equal to the source's.

Fails when jq, helm or PyYAML is missing. Mutations: each defect is injected into the expressions and must be caught.
"""
import json
import os
import re
import shutil
import sys

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable")
    sys.exit(2)
import subprocess
import tempfile

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
CHART = os.path.join(ROOT, "blueprints/openstack/chart")
CD = os.path.join(ROOT, "blueprints/openstack/compositiondefinition.yaml")
if shutil.which("jq") is None:
    print("FAILED MEASUREMENT: jq not on PATH")
    sys.exit(2)

NO = object()


def jq(expr, doc):
    r = subprocess.run(["jq", "-c", expr], input=json.dumps(doc), capture_output=True, text=True)
    if r.returncode:
        return "<jq error: %s>" % r.stderr.strip()[:200]
    out = r.stdout.strip()
    return json.loads(out) if out else NO


ASSET = "compositiondefinition-openstack.yaml"  # a public name: others download it from the release. Renaming it breaks them


def stage(out):
    r = subprocess.run(["bash", os.path.join(ROOT, "hack/stage-release-assets.sh"), "release", "0.0.0", out], cwd=ROOT,
                       capture_output=True, text=True)
    if r.returncode:
        print("FAILED MEASUREMENT: staging the release assets failed: %s" % (r.stderr or r.stdout).strip()[-300:])
        sys.exit(2)


def check_asset(out, problems):
    path = os.path.join(out, ASSET)
    if not os.path.isfile(path):
        problems.append("the release has no asset %s; other charts download it by that name" % ASSET)
        return 1

    def raw(p):
        return [(e.get("forPath"), e.get("expression")) for e in yaml.safe_load(open(p))["spec"].get("statusDataTemplate") or []
                if e.get("forPath") in ("url", "urlLabel")]
    want, got = raw(CD), raw(path)
    for key in ("url", "urlLabel"):
        w, g = [x for k, x in want if k == key], [x for k, x in got if k == key]
        if g != w:
            problems.append("%s: the %s entry differs from compositiondefinition.yaml's (%d entries, want %d)"
                            % (ASSET, key, len(g), len(w)))
    return 3


def asset_mutations(out):
    """Each defect, made in the staged file only, must be caught. Returns the names of those that were not."""
    path = os.path.join(out, ASSET)
    text = open(path).read()
    cd = yaml.safe_load(text)

    def without(key):
        d = yaml.safe_load(text)
        d["spec"]["statusDataTemplate"] = [e for e in cd["spec"]["statusDataTemplate"] if e.get("forPath") != key]
        return yaml.safe_dump(d)

    def edited(key):
        d = yaml.safe_load(text)
        for e in d["spec"]["statusDataTemplate"]:
            if e.get("forPath") == key:
                e["expression"] += " "
        return yaml.safe_dump(d)
    missed = []
    for name, new in (("asset renamed", None), ("asset without url", without("url")), ("asset without urlLabel", without("urlLabel")),
                      ("url edited in the asset", edited("url")), ("urlLabel edited in the asset", edited("urlLabel"))):
        if new is None:
            os.rename(path, path + ".renamed")
        else:
            open(path, "w").write(new)
        found = []
        check_asset(out, found)
        print("    mutation %-34s %s" % (name, "caught: " + found[0][:90] if found else "NOT CAUGHT"))
        if not found:
            missed.append(name)
        if new is None:
            os.rename(path + ".renamed", path)
        open(path, "w").write(text)
    return missed


def entries():
    cd = yaml.safe_load(open(CD))
    got = {}
    for e in cd["spec"]["statusDataTemplate"]:
        if e.get("forPath") in ("url", "urlLabel"):
            if e["forPath"] in got:
                return None, "two entries for %s" % e["forPath"]
            m = re.match(r"^\$\{(.*)\}$", e.get("expression", "").strip(), re.S)
            if not m:
                return None, "%s expression is not ${ jq }" % e["forPath"]
            got[e["forPath"]] = m.group(1)
    if set(got) != {"url", "urlLabel"}:
        return None, "need exactly one url and one urlLabel entry, found %s" % sorted(got)
    return got, None


HORIZON = {"apiVersion": "composition.krateo.io/v0-3-55", "resource": "horizons", "name": "horizon", "namespace": "openstack"}
KEYSTONE = dict(HORIZON, resource="keystones", name="keystone")
SKYLINE = dict(HORIZON, resource="skylines", name="skyline")
PE = {"enabled": True, "baseDomain": "cloud.test"}
PE_SKY = dict(PE, skyline={"enabled": True})


def doc(spec=None, managed=None):
    return {"spec": spec or {}, "status": {"managed": managed if managed is not None else [KEYSTONE]}}


PID = "0123456789abcdef0123456789abcdef"


def cases(label_default="Open the console"):
    L = label_default
    return [
        ("projectId with publicEndpoints + Horizon", doc({"console": {"url": "", "projectId": PID}, "publicEndpoints": PE}, [HORIZON]),
         "https://horizon.cloud.test/auth/switch/%s/" % PID, L),
        ("projectId and console.url: the url wins", doc({"console": {"url": "https://c.test", "projectId": PID}, "publicEndpoints": PE}, [HORIZON]),
         "https://c.test", L),
        ("projectId without publicEndpoints", doc({"console": {"url": "", "projectId": PID}}, [HORIZON]), None, None),
        ("projectId with publicEndpoints but no Horizon", doc({"console": {"projectId": PID}, "publicEndpoints": PE}, [KEYSTONE]), None, None),
        ("projectId only with console.url empty and no domain", doc({"console": {"projectId": PID}, "publicEndpoints": {"enabled": True, "baseDomain": ""}}, [HORIZON]), None, None),
        ("an empty projectId is the plain address", doc({"console": {"projectId": ""}, "publicEndpoints": PE}, [HORIZON]), "https://horizon.cloud.test", L),
        ("a malformed projectId in an unvalidated spec is ignored", doc({"console": {"projectId": "a/b?c"}, "publicEndpoints": PE}, [HORIZON]), "https://horizon.cloud.test", L),
        ("nothing set", doc(), None, None),
        ("a spec with no console key (older Composition)", {"spec": {"profile": "identity"}, "status": {}}, None, None),
        ("console empty", doc({"console": {"url": "", "label": L}}), None, None),
        ("console.url set", doc({"console": {"url": "https://c.test/x", "label": L}}), "https://c.test/x", L),
        ("console.url set, custom label", doc({"console": {"url": "https://c.test", "label": "Go"}}), "https://c.test", "Go"),
        ("console.url set, empty label falls back", doc({"console": {"url": "https://c.test", "label": ""}}), "https://c.test", L),
        ("console.url set, no label key", doc({"console": {"url": "https://c.test"}}), "https://c.test", L),
        ("publicEndpoints with Horizon", doc({"publicEndpoints": PE}, [KEYSTONE, HORIZON]), "https://horizon.cloud.test", L),
        ("publicEndpoints without Horizon", doc({"publicEndpoints": PE}, [KEYSTONE]), None, None),
        ("a Skyline that is not public", doc({"publicEndpoints": PE}, [KEYSTONE, SKYLINE]), None, None),
        ("skyline.enabled false", doc({"publicEndpoints": dict(PE, skyline={"enabled": False})}, [SKYLINE]), None, None),
        ("publicEndpoints with Skyline and no Horizon", doc({"publicEndpoints": PE_SKY}, [KEYSTONE, SKYLINE]), "https://skyline.cloud.test", L),
        ("Skyline and no Horizon: projectId ignored", doc({"console": {"projectId": PID}, "publicEndpoints": PE_SKY}, [SKYLINE]),
         "https://skyline.cloud.test", L),
        ("Horizon wins over Skyline", doc({"publicEndpoints": PE_SKY}, [SKYLINE, HORIZON]), "https://horizon.cloud.test", L),
        ("publicEndpoints off, Skyline managed", doc({"publicEndpoints": {"enabled": False, "baseDomain": "cloud.test", "skyline": {"enabled": True}}}, [SKYLINE]), None, None),
        ("publicEndpoints with Horizon, no baseDomain", doc({"publicEndpoints": {"enabled": True, "baseDomain": ""}}, [HORIZON]), None, None),
        ("publicEndpoints off, Horizon managed", doc({"publicEndpoints": {"enabled": False, "baseDomain": "cloud.test"}}, [HORIZON]), None, None),
        ("both set: explicit wins", doc({"console": {"url": "https://c.test", "label": "Go"}, "publicEndpoints": PE}, [HORIZON]), "https://c.test", "Go"),
        ("nothing managed yet", {"spec": {"publicEndpoints": PE}, "status": {}}, None, None),
    ]


def check(exprs, problems):
    n = 0
    for name, d, want_url, want_label in cases():
        for path, want in (("url", want_url), ("urlLabel", want_label)):
            n += 1
            got = jq(exprs[path], d)
            if got is NO:
                problems.append("%s: %s produced no output (`empty`); null is what clears a field" % (name, path))
            elif got != want:
                problems.append("%s: %s is %r, want %r" % (name, path, got, want))
    for path, e in exprs.items():
        n += 1
        if re.search(r"\bempty\b", e):
            problems.append("%s expression uses `empty`" % path)
        if "example.com" in e or "example.org" in e:
            problems.append("%s expression carries an example address" % path)
    return n


def static(problems, pid_pattern=None):
    n = 0
    values = yaml.safe_load(open(os.path.join(CHART, "values.yaml")))
    schema = json.load(open(os.path.join(CHART, "values.schema.json")))
    c = values.get("console")
    n += 1
    if c != {"url": "", "label": "Open the console", "projectId": "", "requiresAcr": ""}:
        problems.append("values.yaml console default is %r, want url, projectId and requiresAcr empty and label 'Open the console'" % c)
    sc = schema["properties"].get("console", {}).get("properties", {})
    if sc.get("url", {}).get("default") != "" or sc.get("label", {}).get("default") != "Open the console":
        problems.append("the schema's console defaults differ from values.yaml")
    pat = re.compile(sc.get("url", {}).get("pattern", "(?!)"))
    for url, ok in (("", True), ("https://a.b/c?d=e#f", True), ("https://a.b:8443", True), ("http://a.b", False), ("https://a b", False),
                    ("https://a.b/{x}", False), ("https://u:p@a.b", False), ("https://u@a.b/", False), ("a.b", False)):
        n += 1
        if bool(pat.match(url)) != ok:
            problems.append("the url pattern %s %r" % ("refuses" if ok else "accepts", url))
    for f in (os.path.join(CHART, "values.yaml"), os.path.join(CHART, "values.schema.json")):
        t = open(f).read()
        for m in re.finditer(r"console[^\n]*\n(?:[^\n]*\n){0,6}", t):
            if "example." in m.group(0) and "url" in m.group(0) and "https://" in m.group(0):
                problems.append("%s: a console default carries an example address" % os.path.basename(f))
    pp = pid_pattern if pid_pattern is not None else sc.get("projectId", {}).get("pattern", "(?!)")
    ppat = re.compile(pp)
    if sc.get("projectId", {}).get("default") != "":
        problems.append("the schema's console.projectId default is not empty")
    for pid, ok in (("", True), (PID, True), ("a-B_9", True), ("x" * 64, True), ("x" * 65, False), ("a/b", False), ("a?b", False),
                    ("a#b", False), ("a b", False), ("a{b}", False), ("a.b", False), ("../x", False), ("a\nb", False)):
        n += 1
        if bool(ppat.match(pid)) != ok:
            problems.append("the projectId pattern %s %r" % ("refuses" if ok else "accepts", pid))
    kinds = {c["name"]: c["kind"] for c in values["components"]}
    n += 1
    if kinds.get("horizon", "").lower() + "s" != "horizons":
        problems.append("Horizon's kind is %r; the resource name `horizons` does not follow" % kinds.get("horizon"))
    routes = [r for r in values["publicEndpointRoutes"] if r["component"] == "horizon" and r["endpoint"] == "dashboard"]
    n += 1
    if len(routes) != 1 or routes[0]["host"] != "horizon":
        problems.append("publicEndpointRoutes does not give horizon's dashboard the host `horizon`; the expression builds https://horizon.<baseDomain>")
    skyline = [r for r in values["publicEndpointRoutes"] if r["component"] == "skyline"]
    n += 1
    if len(skyline) != 1 or skyline[0]["host"] != "skyline" or kinds.get("skyline", "").lower() + "s" != "skylines":
        problems.append("the expression builds https://skyline.<baseDomain> from the resource `skylines`; the route table or Skyline's kind says otherwise")
    return n


def helm_schema(problems):
    """The schema test: the umbrella is refused with a malformed projectId and renders with a good one (helm validates values)."""
    n = 0
    with tempfile.TemporaryDirectory() as tmp:
        w = os.path.join(tmp, "c")
        shutil.copytree(CHART, w)
        cy = os.path.join(w, "Chart.yaml")
        body = open(cy).read()
        open(cy, "w").write(body.replace("CHART_VERSION", "0.0.0-gate"))
        for pid, ok in (("", True), (PID, True), ("a/b", False), ("a?b", False), ("a b", False), ("a{b}", False), ("x" * 65, False)):
            n += 1
            r = subprocess.run(["helm", "template", "g", w, "--kube-version", "1.36.0", "--set-string", "console.projectId=" + pid],
                               capture_output=True, text=True)
            if (r.returncode == 0) != ok:
                problems.append("helm %s console.projectId=%r (exit %d)" % ("refused" if ok else "accepted", pid, r.returncode))
    return n


def main():
    problems = []
    exprs, err = entries()
    if err:
        print("FAIL: " + err)
        return 1
    n = static(problems) + check(exprs, problems)
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so the schema was not exercised")
        return 2
    n += helm_schema(problems)
    staged = tempfile.TemporaryDirectory()
    stage(staged.name)
    n += check_asset(staged.name, problems)
    if problems:
        print("console link: FAIL")
        for p in problems:
            print("  - " + p)
        return 1
    print("console link: OK -- %d checks" % n)
    muts = {
        "url uses empty": ("url", lambda e: e.replace("else null end", "else empty end")),
        "urlLabel uses empty": ("urlLabel", lambda e: e.replace("else null end", "else empty end")),
        "explicit url loses to Horizon": ("url", lambda e: re.sub(r"if \$u != \"\" then \$u elif", "if false then \"\" elif", e, count=1)),
        "singular horizon": ("url", lambda e: e.replace('"horizons"', '"horizon"')),
        "an example default": ("url", lambda e: e.replace("else null end", 'else "https://console.example.com" end')),
        "label shown without a url": ("urlLabel", lambda e: re.sub(r"else null end", 'else "Open the console" end', e)),
        "projectId ignored": ("url", lambda e: e.replace('"/auth/switch/" + $p + "/"', '""')),
        "projectId overrides console.url": ("url", lambda e: e.replace('if $u != "" then $u elif', 'if $p != "" then "https://x.test/auth/switch/" + $p + "/" elif $u != "" then $u elif', 1)),
        "no baseDomain guard": ("url", lambda e: e.replace('and ((.spec.publicEndpoints.baseDomain // "") != "") ', "")),
    }
    bad = []
    for name, (key, fn) in muts.items():
        m = dict(exprs)
        m[key] = fn(exprs[key])
        if m[key] == exprs[key]:
            print("FAILED MEASUREMENT: mutation %r changed nothing" % name)
            return 2
        found = []
        check(m, found)
        print("    mutation %-34s %s" % (name, "caught: " + found[0][:90] if found else "NOT CAUGHT"))
        if not found:
            bad.append(name)
    for name, pat in (("a malformed projectId accepted", "^.*$"), ("a path in projectId accepted", "^[A-Za-z0-9_/-]{0,64}$")):
        found = []
        static(found, pid_pattern=pat)
        print("    mutation %-34s %s" % (name, "caught: " + found[0][:90] if found else "NOT CAUGHT"))
        if not found:
            bad.append(name)
    bad += asset_mutations(staged.name)
    return 1 if bad else 0


sys.exit(main())
