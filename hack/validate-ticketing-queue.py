#!/usr/bin/env python3
"""The composition says which help desk queue its requests go to: status.ticketing.queue.

    hack/validate-ticketing-queue.py [repo-root]

blueprints/openstack/compositiondefinition.yaml has exactly one statusDataTemplate entry for `ticketing.queue`, with no key
besides forPath and expression (its type is then core-provider's default, a string). Its jq is EXECUTED (jq binary):

  a spec without blueprintContract, or with an empty queue   the chart's default, blueprintContract.ticketing.routing.queue
                                                             of blueprints/openstack/chart/values.yaml
  the queue set in the spec                                  that queue

The default is written twice, because the expression sees only the composition; this check holds the two equal. Never
`empty` or null: the portal routes by this field, and accepts only ^[a-z0-9_-]{1,63}$, which the default must satisfy.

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
PATH = "ticketing.queue"
FORM = re.compile(r"[a-z0-9_-]{1,63}")


def jq(expr, doc):
    r = subprocess.run(["jq", "-c", expr], input=json.dumps(doc), capture_output=True, text=True)
    if r.returncode:
        return "<jq error: %s>" % r.stderr.strip()[:200]
    return json.loads(r.stdout) if r.stdout.strip() else "<no output>"


def spec(queue):
    return {"spec": {"blueprintContract": {"ticketing": {"routing": {"queue": queue}}}}}


def check(template, default):
    if not isinstance(default, str) or not default:
        return ["values.yaml has no blueprintContract.ticketing.routing.queue"]
    if not FORM.fullmatch(default):
        return ["the default %r is not of the form the portal accepts, [a-z0-9_-]{1,63}" % default]
    got = [e for e in template if e.get("forPath") == PATH]
    if len(got) != 1:
        return ["%d statusDataTemplate entries for %s, want 1" % (len(got), PATH)]
    e, bad = got[0], []
    if set(e) != {"forPath", "expression"}:
        bad.append("the %s entry has the keys %s, want forPath and expression only" % (PATH, sorted(e)))
    m = re.match(r"^\$\{(.*)\}$", str(e.get("expression", "")).strip(), re.S)
    if not m:
        return bad + ["the %s expression is not ${ jq }" % PATH]
    for name, doc, want in (("a spec without blueprintContract", {"spec": {"profile": "identity"}, "status": {}}, default),
                            ("a composition with no spec", {}, default),
                            ("ticketing without routing", {"spec": {"blueprintContract": {"ticketing": {}}}}, default),
                            ("an empty queue", spec(""), default),
                            ("the default, written out", spec(default), default),
                            ("another queue", spec("team-b"), "team-b")):
        r = jq(m.group(1), doc)
        if r != want:
            bad.append("%s: %r, want %r" % (name, r, want))
    return bad


def main():
    cd = yaml.safe_load(open(os.path.join(ROOT, "blueprints/openstack/compositiondefinition.yaml")))
    values = yaml.safe_load(open(os.path.join(ROOT, "blueprints/openstack/chart/values.yaml")))
    template = cd["spec"]["statusDataTemplate"]
    default = (((values.get("blueprintContract") or {}).get("ticketing") or {}).get("routing") or {}).get("queue")
    bad = check(template, default)
    if bad:
        print("ticketing queue: FAIL")
        for b in bad:
            print("  - " + b)
        return 1
    print("ticketing queue: OK -- status.%s follows the setting, default %s" % (PATH, default))
    i = next(n for n, e in enumerate(template) if e["forPath"] == PATH)

    def mut(fn):
        t = copy.deepcopy(template)
        fn(t)
        if t == template:
            print("FAILED MEASUREMENT: a mutation changed nothing")
            sys.exit(2)
        return t

    def swap(a, b):
        return lambda t: t[i].update(expression=t[i]["expression"].replace(a, b))
    typo = default[:-1] + ("x" if default[-1] != "x" else "y")
    cases = {
        "one letter of the default changed": (mut(swap('"%s"' % default, '"%s"' % typo)), default),
        "the chart's default changed alone": (template, typo),
        "the entry missing": (mut(lambda t: t.pop(i)), default),
        "the entry twice": (mut(lambda t: t.append(dict(t[i]))), default),
        "a fixed text, the setting ignored": (mut(lambda t: t[i].update(expression='${ "%s" }' % default)), default),
        "an extra key": (mut(lambda t: t[i].update(preserveUnknownFields=True)), default),
        "no output": (mut(lambda t: t[i].update(expression="${ empty }")), default),
        "an empty queue passed on": (mut(lambda t: t[i].update(expression='${ .spec.blueprintContract.ticketing.routing.queue // "%s" }' % default)), default),
        "the chart's setting gone": (template, None),
        "a default the portal refuses": (mut(swap('"%s"' % default, '"Open Stack"')), "Open Stack"),
    }
    missed = 0
    for name, (t, d) in cases.items():
        found = check(t, d)
        print("    mutation %-36s %s" % (name, "caught: " + found[0][:90] if found else "NOT CAUGHT"))
        missed += not found
    return 1 if missed else 0


sys.exit(main())
