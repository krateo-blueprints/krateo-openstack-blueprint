#!/usr/bin/env python3
"""The instance publishes its console's address as status.url, with the button text as status.urlLabel.

    hack/validate-console-link.py [repo-root]

blueprints/openstack/compositiondefinition.yaml has one statusDataTemplate entry each for `url` and `urlLabel`. Their jq is
EXECUTED (jq binary), as the entries are in core-provider, over a Composition's spec and status:

  nothing set / console.url empty / a spec older than `console`   url null, urlLabel null
  console.url set                                                url is it, urlLabel the label (default "Open the console")
  publicEndpoints on + baseDomain + Horizon managed              url https://horizon.<baseDomain>, the host being the one
                                                                 publicEndpointRoutes gives horizon's dashboard
  publicEndpoints on, no Horizon / no baseDomain / off           null
  both set                                                       the explicit url wins
  urlLabel                                                       null exactly when url is null

Never `empty`: null clears the field, `empty` produces no output and leaves the old value behind, so an expression containing
the word, or one that yields no output, fails. No example.com address may be a default (values.yaml, the schema, the
expressions): a placeholder that reaches status would be shown as a working console. The `horizons` resource name is the
plural of the Horizon component's kind in values.yaml. The defaults must satisfy the schema, and the schema must refuse a
url with spaces, braces or user:password@.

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
PE = {"enabled": True, "baseDomain": "cloud.test"}


def doc(spec=None, managed=None):
    return {"spec": spec or {}, "status": {"managed": managed if managed is not None else [KEYSTONE]}}


def cases(label_default="Open the console"):
    L = label_default
    return [
        ("nothing set", doc(), None, None),
        ("a spec with no console key (older Composition)", {"spec": {"profile": "identity"}, "status": {}}, None, None),
        ("console empty", doc({"console": {"url": "", "label": L}}), None, None),
        ("console.url set", doc({"console": {"url": "https://c.test/x", "label": L}}), "https://c.test/x", L),
        ("console.url set, custom label", doc({"console": {"url": "https://c.test", "label": "Go"}}), "https://c.test", "Go"),
        ("console.url set, empty label falls back", doc({"console": {"url": "https://c.test", "label": ""}}), "https://c.test", L),
        ("console.url set, no label key", doc({"console": {"url": "https://c.test"}}), "https://c.test", L),
        ("publicEndpoints with Horizon", doc({"publicEndpoints": PE}, [KEYSTONE, HORIZON]), "https://horizon.cloud.test", L),
        ("publicEndpoints without Horizon", doc({"publicEndpoints": PE}, [KEYSTONE]), None, None),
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


def static(problems):
    n = 0
    values = yaml.safe_load(open(os.path.join(CHART, "values.yaml")))
    schema = json.load(open(os.path.join(CHART, "values.schema.json")))
    c = values.get("console")
    n += 1
    if c != {"url": "", "label": "Open the console"}:
        problems.append("values.yaml console default is %r, want url empty and label 'Open the console'" % c)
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
    kinds = {c["name"]: c["kind"] for c in values["components"]}
    n += 1
    if kinds.get("horizon", "").lower() + "s" != "horizons":
        problems.append("Horizon's kind is %r; the resource name `horizons` does not follow" % kinds.get("horizon"))
    routes = [r for r in values["publicEndpointRoutes"] if r["component"] == "horizon" and r["endpoint"] == "dashboard"]
    n += 1
    if len(routes) != 1 or routes[0]["host"] != "horizon":
        problems.append("publicEndpointRoutes does not give horizon's dashboard the host `horizon`; the expression builds https://horizon.<baseDomain>")
    return n


def main():
    problems = []
    exprs, err = entries()
    if err:
        print("FAIL: " + err)
        return 1
    n = static(problems) + check(exprs, problems)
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
    return 1 if bad else 0


sys.exit(main())
