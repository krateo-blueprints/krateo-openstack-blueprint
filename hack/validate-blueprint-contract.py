#!/usr/bin/env python3
"""The blueprintContract stanza is complete, and the descriptor is published whole, with this installation's own addresses.

0.3.76 to 0.3.79 were published without `capabilities` and `ticketing.routing.queue`, which contract v2 requires, and
their descriptor pointed at skyline.openstack.example.com on every installation: right in form, wrong in fact.

  1. values.yaml holds every section contract v2 requires, and a well-formed ticketing.routing.queue;
  2. no capability asks for a verb outside the contract's list;
  3. with publicEndpoints on, no descriptor address is a placeholder and each is on the installation's domain;
  4. an address set by the deployment is published unchanged, and console.url wins for the deep link;
  5. without an address for both the deep link and the logout, no descriptor is rendered and NOTES.txt says why; with
     console.url alone as well;
  6. a published descriptor passes the released contract validator (blueprint-contract-spec, tag 2.0.0), and the same
     validator refuses it with deepLink or the logout address removed (planted faults);
  7. every other rendered object is the same with and without the descriptor;
  8. no token-rescope step is declared or published, also when an instance still holds the one earlier charts defaulted:
     nothing performs it;
  9. an order may carry one address of the contract alone: the schema asks for no neighbour in blueprintContract, its sso
     and its sso.logout (the chart's values hold them, 1), and the descriptor carries that address beside the others.

The validator is built from the released tag (needs git, go and the network); CONTRACT_VALIDATOR=<binary> uses a built one.

Usage: hack/validate-blueprint-contract.py [repo-root]
"""
import copy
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
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)
if shutil.which("helm") is None:
    print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
    sys.exit(2)

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
CHART = ROOT / "blueprints/openstack/chart"
REQUIRED = ("version", "blueprint", "identity", "roleMapping", "capabilities", "sso", "usage", "health", "tagging", "ticketing")
VERBS = {"get", "list", "watch", "create", "update", "patch", "delete", "deletecollection", "*"}
PUBLIC = {"publicEndpoints": {"enabled": True, "baseDomain": "cloud.test", "tls": {"issuerRef": {"name": "ca"}},
                              "networkPolicy": {"nodeCIDRs": ["192.0.2.0/24"]}}}
SPEC = "https://github.com/krateo-platformops/blueprint-contract-spec"
SPEC_TAG, SPEC_SHA = "2.0.0", "62f490de21602439c457d0d95a3ab8125aac7f3e"
OWN_LOGOUT = {"blueprintContract": {"sso": {"logout": {"backchannelLogoutUrl": "https://console.test/out"}}}}
CONSOLE = {"console": {"url": "https://console.test/x"}}
bad = []
PROBE = "notes-probe"
# `helm template` does not print NOTES.txt, and `helm install --dry-run` wants a cluster: a probe in the temporary copy of
# the chart renders it into a ConfigMap.
PROBE_TEMPLATE = """apiVersion: v1
kind: ConfigMap
metadata:
  name: notes-probe
data:
  notes: {{ include (print $.Template.BasePath "/NOTES.txt") . | trim | quote }}
"""


def check(ok, text):
    print(f"  {'ok ' if ok else 'BAD'} {text}")
    if not ok:
        bad.append(text)


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        sys.exit(f"FAILED MEASUREMENT: {' '.join(cmd)}: {(r.stderr or r.stdout)[-1500:]}")
    return r.stdout


def released_validator(td):
    built = os.environ.get("CONTRACT_VALIDATOR")
    if built:
        return built
    if shutil.which("git") is None or shutil.which("go") is None:
        sys.exit("FAILED MEASUREMENT: git and go are needed to build the released contract validator")
    src, out = Path(td) / "spec", Path(td) / "contract-validator"
    run(["git", "clone", "--quiet", "--depth", "1", "--branch", SPEC_TAG, SPEC, str(src)])
    head = run(["git", "-C", str(src), "rev-parse", "HEAD"]).strip()
    if head != SPEC_SHA:
        sys.exit(f"FAILED MEASUREMENT: tag {SPEC_TAG} is at {head}, not the released {SPEC_SHA}")
    run(["go", "build", "-o", str(out), "./cmd/contract-validator"], cwd=src)
    return str(out)


def validate(binary, contract, td):
    f = Path(td) / "contract.yaml"
    f.write_text(yaml.safe_dump({"blueprintContract": contract}))
    r = subprocess.run([binary, str(f)], capture_output=True, text=True)
    if r.returncode not in (0, 1):
        sys.exit(f"FAILED MEASUREMENT: the contract validator exits {r.returncode}: {r.stderr[:800]}")
    return r.returncode, r.stdout.strip()


def render(chart, values, td):
    """(descriptor or None, every other object, NOTES.txt) of one install of the chart."""
    vf = Path(td) / "v.yaml"
    vf.write_text(yaml.safe_dump(values))
    args = [str(chart), "--namespace", "openstack-system", "--values", str(vf)]
    docs = [d for d in yaml.safe_load_all(run(["helm", "template", "o", *args])) if isinstance(d, dict)]
    probe = [d for d in docs if (d.get("metadata") or {}).get("name") == PROBE]
    docs = [d for d in docs if d not in probe]
    notes = probe[0]["data"]["notes"] if probe else ""
    found = [d for d in docs if d.get("kind") == "ConfigMap"
             and (d["metadata"].get("labels") or {}).get("krateo.io/blueprint-descriptor") == "true"]
    if len(found) > 1:
        sys.exit(f"FAILED MEASUREMENT: {len(found)} descriptor ConfigMaps rendered")
    others = [d for d in docs if d not in found]
    if not others:
        sys.exit("FAILED MEASUREMENT: the render holds no object besides the descriptor")
    got = yaml.safe_load(found[0]["data"]["blueprintContract.yaml"]) if found else None
    return got, others, notes


def descriptor(chart, values, td):
    got = render(chart, values, td)[0]
    if got is None:
        sys.exit(f"FAILED MEASUREMENT: no descriptor ConfigMap rendered with {values}")
    return got


def addresses(c):
    s = c["sso"]
    return (s.get("deepLink") or {}).get("urlTemplate"), s["logout"].get("backchannelLogoutUrl")


def pre_redirect(c):
    return (c["sso"].get("deepLink") or {}).get("preRedirect")


stanza = yaml.safe_load((CHART / "values.yaml").read_text())["blueprintContract"]
print("values.yaml, blueprintContract:")
for key in REQUIRED:
    check(bool(stanza.get(key)), f"{key} is set")
queue = ((stanza.get("ticketing") or {}).get("routing") or {}).get("queue") or ""
check(bool(re.fullmatch(r"[a-z0-9_-]{1,63}", queue)), f"ticketing.routing.queue is well formed: {queue!r}")
verbs = {v for c in stanza.get("capabilities") or [] for r in c["rules"] for v in r["verbs"]}
check(bool(verbs) and verbs <= VERBS, f"capabilities use the contract's verbs only: {sorted(verbs)}")
pre = ((stanza.get("sso") or {}).get("deepLink") or {}).get("preRedirect") or {}
check(pre.get("type") != "token-rescope", "no token-rescope step is declared")

with tempfile.TemporaryDirectory() as td:
    chart = Path(td) / "chart"
    shutil.copytree(CHART, chart)
    for f in ("Chart.yaml", "values.yaml", "values.schema.json"):
        p = chart / f
        p.write_text(p.read_text().replace("CHART_VERSION", "0.0.0-validate"))
    if (ROOT / "charts/helm-toolkit").is_dir():
        shutil.copytree(ROOT / "charts/helm-toolkit", chart / "charts/helm-toolkit", dirs_exist_ok=True)

    if (chart / "templates/NOTES.txt").is_file():
        (chart / "templates/zz-notes-probe.yaml").write_text(PROBE_TEMPLATE)
    binary = released_validator(td)
    print("without both addresses:")
    reason = ("console.url", "blueprintContract.sso.logout.backchannelLogoutUrl", "publicEndpoints", "Horizon")
    for name, values in (("nothing set", {}), ("console.url alone", CONSOLE), ("the logout address alone", OWN_LOGOUT),
                         ("public addresses without Horizon", {**PUBLIC, "enabled": ["keystone"]})):
        got, _, notes = render(chart, values, td)
        check(got is None, f"{name}: no descriptor is rendered")
        check(all(w in notes for w in reason) and len(notes.splitlines()) == 1, f"{name}: NOTES.txt names the settings")

    print("with both addresses:")
    got, _, notes = render(chart, PUBLIC, td)
    if got is None:
        sys.exit("FAILED MEASUREMENT: no descriptor with public addresses")
    want = ("https://horizon.cloud.test/auth/switch/{project}/", "https://horizon.cloud.test/auth/backchannel-logout/")
    check(addresses(got) == want, f"with public addresses: {addresses(got)}")
    check("descriptor" not in notes, "NOTES.txt says nothing about a missing descriptor")
    check(pre_redirect(got) is None, "no step before the redirect is published")
    rc, out = validate(binary, got, td)
    check(rc == 0, f"the released validator accepts it: {out}")
    for drop, parent in (("deepLink", ()), ("backchannelLogoutUrl", ("logout",))):
        planted = yaml.safe_load(yaml.safe_dump(got))
        node = planted["sso"]
        for k in parent:
            node = node[k]
        del node[drop]
        rc, out = validate(binary, planted, td)
        check(rc == 1 and drop in out, f"planted: without {drop} the released validator refuses it (exit {rc})")

    both = {**CONSOLE, **OWN_LOGOUT}
    got, with_others, _ = render(chart, both, td)
    check(got is not None and addresses(got) == ("https://console.test/x", "https://console.test/out"),
          "console.url with an own logout address is published")
    if got is not None:
        rc, out = validate(binary, got, td)
        check(rc == 0, f"the released validator accepts it: {out}")

    saml = {**CONSOLE, "blueprintContract": {"sso": {"logout": {"mode": "saml-slo", "sloUrl": "https://console.test/slo"}}}}
    got = descriptor(chart, saml, td)
    rc, out = validate(binary, got, td)
    check(rc == 0, f"saml-slo with console.url and sloUrl is published and accepted: {out}")

    print("what does not depend on the descriptor:")
    check(render(chart, CONSOLE, td)[1] == with_others, "console.url with and without a descriptor: every other object is the same")
    cd = yaml.safe_load((ROOT / "blueprints/openstack/compositiondefinition.yaml").read_text())
    exprs = [e["expression"] for e in cd["spec"]["statusDataTemplate"] if e["forPath"] == "ticketing.queue"]
    check(len(exprs) == 1 and ".spec.blueprintContract.ticketing" in exprs[0] and "sso" not in exprs[0]
          and "console" not in exprs[0], "status.ticketing.queue reads only the composition's ticketing setting")

    print("addresses:")
    got = addresses(descriptor(chart, {**PUBLIC, **CONSOLE}, td))
    check(got == ("https://console.test/x", want[1]), f"console.url wins for the deep link: {got[0]}")
    own = {"sso": {"deepLink": {"urlTemplate": "https://own.test/{project}"},
                   "logout": {"backchannelLogoutUrl": "https://notexample.com/out"}}}
    got = addresses(descriptor(chart, {**PUBLIC, "blueprintContract": own}, td))
    check(got == ("https://own.test/{project}", "https://notexample.com/out"), f"a deployment's own addresses stay: {got}")
    stored = {"sso": {"deepLink": {"preRedirect": {"type": "token-rescope",
                                                   "endpoint": "https://keystone.openstack.example.com/v3/auth/tokens"}}}}
    got = pre_redirect(descriptor(chart, {**PUBLIC, "blueprintContract": stored}, td))
    check(got is None, "a stored token-rescope step is not published")
    custom = {"type": "custom", "endpoint": "https://step.test/x"}
    got = pre_redirect(descriptor(chart, {**PUBLIC, "blueprintContract": {"sso": {"deepLink": {"preRedirect": custom}}}}, td))
    check(got == custom, f"a deployment's own custom step stays: {got}")

    print("one address alone:")
    one = {"sso": {"logout": {"backchannelLogoutUrl": "https://horizon.own.test/out"}}}
    node = json.loads((CHART / "values.schema.json").read_text())["properties"]["blueprintContract"]
    for name in ("blueprintContract", "sso", "logout"):
        node = node if name == "blueprintContract" else node["properties"][name]
        check(not node.get("required"), f"the schema asks for no neighbour in {name}: {node.get('required')}")
    want = copy.deepcopy(descriptor(chart, PUBLIC, td))
    want["sso"]["logout"].update(one["sso"]["logout"])
    check(descriptor(chart, {**PUBLIC, "blueprintContract": one}, td) == want,
          "the descriptor carries that address, the rest unchanged")

print(f"\n{len(bad)} problem(s)" if bad else "\nthe stanza is complete and the descriptor is published whole, with the installation's addresses, or not at all")
sys.exit(1 if bad else 0)
