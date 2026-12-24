#!/usr/bin/env python3
"""status.urlRequiresAcr: status shows the sign-in level the console asks for, as set in spec.console.requiresAcr.

    hack/validate-url-requires-acr.py [repo-root]

blueprints/openstack/compositiondefinition.yaml has exactly one statusDataTemplate entry for `urlRequiresAcr`, with no key
besides forPath and expression. Its jq is EXECUTED (jq binary): a level is shown exactly as set; not set, empty or malformed
gives null, which leaves the field out. Never an empty text. The chart's default is empty and satisfies the schema, whose
pattern accepts the same values as the expression.

Fails when jq or PyYAML is missing. Mutations: each defect is injected and must be caught.
"""
import copy
import json
import os
import re
import shutil
import subprocess
import sys

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable")
    sys.exit(2)
if shutil.which("jq") is None:
    print("FAILED MEASUREMENT: jq not on PATH")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
PATH = "urlRequiresAcr"
GOOD = ("silver", "level-2.b", "a_1", "x" * 64)
BAD = ("a b", "a/b", "{x}", "x" * 65, " silver", "silver\n")


def jq(expr, doc):
    r = subprocess.run(["jq", "-c", expr], input=json.dumps(doc), capture_output=True, text=True)
    if r.returncode:
        return "<jq error: %s>" % r.stderr.strip()[:200]
    return json.loads(r.stdout) if r.stdout.strip() else "<no output>"


def spec(level):
    return {"spec": {"console": {"requiresAcr": level}}, "status": {}}


CASES = [("the level %.12r" % v, spec(v), v) for v in GOOD] + [("the malformed level %.12r" % v, spec(v), None) for v in BAD] + [
    ("a spec without console", {"spec": {"profile": "identity"}, "status": {}}, None),
    ("a console without the setting", {"spec": {"console": {"url": "https://c.test"}}}, None),
    ("a console that is null", {"spec": {"console": None}}, None),
    ("a composition with no spec", {}, None),
    ("an empty level", spec(""), None),
    ("a level that is no text", spec(3), None),
]


def check(template, default, schema):
    bad = []
    if default != "":
        bad.append("values.yaml: console.requiresAcr is %r, want empty" % (default,))
    if schema.get("type") != "string" or schema.get("default") != "":
        bad.append("the schema's console.requiresAcr is not a string that is empty by default")
    for v, ok in [("", True)] + [(v, True) for v in GOOD] + [(v, False) for v in BAD if not v.endswith("\n")]:
        if bool(re.search(schema.get("pattern", "(?!)"), v)) != ok:
            bad.append("the schema's pattern %s %.12r" % ("refuses" if ok else "accepts", v))
    got = [e for e in template if e.get("forPath") == PATH]
    if len(got) != 1:
        return bad + ["%d statusDataTemplate entries for %s, want 1" % (len(got), PATH)]
    if set(got[0]) != {"forPath", "expression"}:
        bad.append("the %s entry has the keys %s, want forPath and expression only" % (PATH, sorted(got[0])))
    m = re.match(r"^\$\{(.*)\}$", str(got[0].get("expression", "")).strip(), re.S)
    if not m:
        return bad + ["the %s expression is not ${ jq }" % PATH]
    for name, doc, want in CASES:
        r = jq(m.group(1), doc)
        if r != want:
            bad.append("%s: %r, want %r" % (name, r, want))
    return bad


def main():
    template = yaml.safe_load(open(os.path.join(ROOT, "blueprints/openstack/compositiondefinition.yaml")))["spec"]["statusDataTemplate"]
    values = yaml.safe_load(open(os.path.join(ROOT, "blueprints/openstack/chart/values.yaml")))
    schema = json.load(open(os.path.join(ROOT, "blueprints/openstack/chart/values.schema.json")))
    default = (values.get("console") or {}).get("requiresAcr")
    sc = schema["properties"]["console"]["properties"].get("requiresAcr") or {}
    bad = check(template, default, sc)
    if bad:
        print("console sign-in level: FAIL")
        for b in bad:
            print("  - " + b)
        return 1
    print("console sign-in level: OK -- status.%s follows the setting in %d cases" % (PATH, len(CASES)))
    i = next(n for n, e in enumerate(template) if e["forPath"] == PATH)

    def mut(fn):
        t = copy.deepcopy(template)
        fn(t)
        return t

    def text(expr):
        return mut(lambda t: t[i].update(expression=expr))
    muts = {
        "the entry missing": (mut(lambda t: t.pop(i)), default, sc),
        "the entry twice": (mut(lambda t: t.append(dict(t[i]))), default, sc),
        "an extra key": (mut(lambda t: t[i].update(preserveUnknownFields=True)), default, sc),
        "no output": (text("${ empty }"), default, sc),
        "a fixed text": (text('${ "silver" }'), default, sc),
        "an empty text instead of nothing": (text('${ .spec.console.requiresAcr // "" }'), default, sc),
        "a malformed level passed on": (text('${ (.spec.console.requiresAcr // "") | if . == "" then null else . end }'), default, sc),
        "a default that is a level": (template, "silver", sc),
        "the setting gone": (template, None, sc),
        "a schema that accepts anything": (template, default, dict(sc, pattern="^.*$")),
        "a schema without the setting": (template, default, {}),
    }
    missed = 0
    for name, args in muts.items():
        found = check(*args)
        print("    mutation %-34s %s" % (name, "caught: " + found[0][:90] if found else "NOT CAUGHT"))
        missed += not found
    return 1 if missed else 0


sys.exit(main())
