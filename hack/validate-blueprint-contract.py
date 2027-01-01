#!/usr/bin/env python3
"""The blueprintContract stanza is complete, and the descriptor is published whole, with this installation's own addresses.

0.3.76 to 0.3.79 were published without `capabilities` and `ticketing.routing.queue`, which contract v2 requires, and
their descriptor pointed at skyline.openstack.example.com on every installation: right in form, wrong in fact.

  1. values.yaml holds every section contract v2 requires, and a well-formed ticketing.routing.queue;
  2. no capability asks for a verb outside the contract's list;
  3. with publicEndpoints and Horizon's sign-out receiver on, no descriptor address is a placeholder and each is on the installation's domain;
  4. an address set by the deployment is published unchanged, and console.url wins for the deep link;
  5. without an address for both the deep link and the logout, no descriptor is rendered and NOTES.txt says why; with
     console.url alone as well;
  6. a published descriptor passes the released contract validator (blueprint-contract-spec, tag 2.0.0), and the same
     validator refuses it with deepLink or the logout address removed (planted faults);
  7. every other rendered object is the same with and without the descriptor;
  8. no token-rescope step is declared or published, also when an instance still holds the one earlier charts defaulted:
     nothing performs it;
  9. console.horizonUrl gives the logout address, below an address set in the contract and above publicEndpoints, only
     where Horizon is selected and its sign-out receiver is on, never a placeholder; else NOTES.txt gives the reason. The
     same receiver rule holds for publicEndpoints; a chart without the rule must fail these cases (planted fault). The
     path is the one the horizon chart serves. Values that are no plain https host are refused. The rule holds in every
     logout mode: with saml-slo, whose descriptor needs no such address, none is published either (planted fault);
 10. an order may set the open ticketing fields alone: the schema asks for no section of blueprintContract, the chart's
     values hold the others, and the descriptor is complete and accepted;
 11. no value of the contract emptied (null, at every path) makes the chart publish a descriptor the released validator
     refuses;
 12. no address under example.com is published, whatever it comes from;
 13. the ConfigMap <release>-descriptor-not-published is there exactly when no descriptor is, and says what NOTES.txt says.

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
RECEIVER = {"componentValues": {"horizon": {"conf": {"horizon": {"backchannel_logout": {
    "enabled": True, "issuer": "https://id.test", "audience": "a", "jwks_url": "https://id.test/jwks",
    "forward_url": "http://keystone.test/x"}}}}}}
ROUTES = {"publicEndpoints": {"enabled": True, "baseDomain": "cloud.test", "tls": {"issuerRef": {"name": "ca"}},
                              "networkPolicy": {"nodeCIDRs": ["192.0.2.0/24"]}}}
PUBLIC = {**ROUTES, **RECEIVER}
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
    # The reason is where an operator reads it exactly when there is no descriptor, in NOTES.txt's words.
    missing = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "o-descriptor-not-published"]
    reasons = [d["data"]["reason"] for d in missing]
    if len(reasons) != (0 if found else 1) or any(not r or r not in notes for r in reasons) \
            or any("krateo.io/blueprint-descriptor" in (d["metadata"].get("labels") or {}) for d in missing):
        check(False, f"the reason for a missing descriptor: {len(found)} descriptor(s), reasons {reasons}, with {str(values)[:300]}")
    others = [d for d in docs if d not in found and d not in missing]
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
    for name, values in (("nothing set", {}), ("console.url alone", CONSOLE), ("the logout address alone", OWN_LOGOUT)):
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

    print("saml-slo and the address of the other mode:")
    off = {"horizon": {"conf": {"horizon": {"backchannel_logout": {"enabled": False}}}}}
    both_on = {**saml, "enabled": ["keystone", "horizon"], **RECEIVER}
    at = {"console": {**CONSOLE["console"], "horizonUrl": "https://horizon.own.test"}}
    got = descriptor(chart, {**both_on, **at}, td)
    check(addresses(got)[1] == "https://horizon.own.test/auth/backchannel-logout/", f"the receiver on: {addresses(got)[1]}")
    unanswered = (
        ("horizonUrl, the receiver off", {**both_on, **at, "componentValues": off}),
        ("horizonUrl, the receiver not named", {**saml, **at, "enabled": ["keystone", "horizon"]}),
        ("horizonUrl, Horizon not selected", {**both_on, **at, "enabled": ["keystone"]}),
        ("public addresses, the receiver off", {**saml, **ROUTES, "componentValues": off}),
        ("horizonUrl a placeholder, the receiver on",
         {**both_on, "console": {**CONSOLE["console"], "horizonUrl": "https://horizon.example.com"}}))
    for name, values in unanswered:
        got, _, notes = render(chart, values, td)
        rc, out = validate(binary, got, td) if got else (None, "no descriptor")
        check(rc == 0 and "backchannelLogoutUrl" not in got["sso"]["logout"] and "descriptor" not in notes,
              f"{name}: published without that address, accepted: {out}")
    planted = Path(td) / "planted-saml"
    shutil.copytree(chart, planted)
    f = planted / "templates/_blueprint-descriptor.tpl"
    rule = 'if not (include "openstack.logoutAddressUnused" .)'
    check(f.read_text().count(rule) == 1, "planted: the rule for every mode is found")
    f.write_text(f.read_text().replace(rule, 'if or (eq ($out.mode | default "") "saml-slo") (not (include "openstack.logoutAddressUnused" .))'))
    leaks = [name for name, values in unanswered
             if "backchannelLogoutUrl" in ((render(planted, values, td)[0] or {}).get("sso") or {}).get("logout", {})]
    check(len(leaks) == len(unanswered), f"planted: a saml-slo exempt from the rule is noticed in every case: {leaks}")

    print("placeholders:")
    for name, setting, values in (
            ("baseDomain", "publicEndpoints", {**PUBLIC, "publicEndpoints": {**ROUTES["publicEndpoints"], "baseDomain": "cloud.example.com"}}),
            ("console.url", "console.url", {**CONSOLE, **OWN_LOGOUT, "console": {"url": "https://console.example.com/x"}}),
            ("console.url with a port", "console.url", {**CONSOLE, **OWN_LOGOUT, "console": {"url": "https://console.example.com:8443/x"}}),
            ("sloUrl", "blueprintContract.sso.logout.sloUrl", {**CONSOLE, "blueprintContract": {"sso": {"logout": {"mode": "saml-slo", "sloUrl": "https://idp.example.com/slo"}}}})):
        got, _, notes = render(chart, values, td)
        check(got is None and notes.startswith(f"No blueprint descriptor is published: {setting} gives no ")
              and "its host is under example.com, a placeholder" in notes and len(notes.splitlines()) == 1,
              f"{name} under example.com: no descriptor, NOTES.txt says why: {notes[-160:]}")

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

    print("console.horizonUrl:")
    host = {"console": {**CONSOLE["console"], "horizonUrl": "https://horizon.own.test"}}
    external = {**host, "enabled": ["keystone", "horizon"], **RECEIVER}
    routes = (ROOT / "blueprints/horizon/chart/files/krateo_backchannel/urls.py").read_text()
    check('path("backchannel-logout/"' in routes, "the horizon chart's receiver serves the path the address names")
    published = "https://horizon.own.test/auth/backchannel-logout/"
    for name, values in (("an external order", external),
                         ("a slash at the end", {**external, "console": {**host["console"], "horizonUrl": "https://horizon.own.test/"}}),
                         ("with public addresses too", {**PUBLIC, **external})):
        got, _, notes = render(chart, values, td)
        check(got is not None and addresses(got) == ("https://console.test/x", published), f"{name}: {got and addresses(got)}")
        if got is not None:
            rc, out = validate(binary, got, td)
            check(rc == 0 and "descriptor" not in notes, f"{name}: the released validator accepts it: {out}")
    got = descriptor(chart, {**external, **OWN_LOGOUT}, td)
    check(addresses(got)[1] == "https://console.test/out", "an address set in the contract wins")
    off = {"horizon": {"conf": {"horizon": {"backchannel_logout": {"enabled": False}}}}}
    held_back = (
        ("horizonUrl, the receiver off", {**external, "componentValues": off}, "console.horizonUrl", "backchannel_logout.enabled"),
        ("horizonUrl, the receiver not named", {**external, "componentValues": {}}, "console.horizonUrl", "backchannel_logout.enabled"),
        ("horizonUrl, componentValues null", {**external, "componentValues": None}, "console.horizonUrl", "backchannel_logout.enabled"),
        ("horizonUrl, the receiver off, public addresses on", {**ROUTES, **external, "componentValues": off},
         "console.horizonUrl", "backchannel_logout.enabled"),
        ("horizonUrl, Horizon not selected", {**external, "enabled": ["keystone"]}, "console.horizonUrl", "not among the components"),
        ("horizonUrl a placeholder", {**external, "console": {**host["console"], "horizonUrl": "https://Horizon.Example.com"}},
         "console.horizonUrl", "placeholder"),
        ("horizonUrl, no console.url", {**external, "console": {"horizonUrl": "https://horizon.own.test"}}, "set console.url", ""),
        ("public addresses, the receiver not named", ROUTES, "publicEndpoints gives", "backchannel_logout.enabled"),
        ("public addresses, the receiver off", {**ROUTES, "componentValues": off}, "publicEndpoints gives", "backchannel_logout.enabled"),
        ("public addresses and console.url, the receiver off", {**ROUTES, **CONSOLE}, "publicEndpoints gives", "backchannel_logout.enabled"),
        ("public addresses without Horizon", {**PUBLIC, "enabled": ["keystone"]}, "publicEndpoints gives", "not among the components"))
    for name, values, *why in held_back:
        got, _, notes = render(chart, values, td)
        check(got is None and all(w in notes for w in why) and len(notes.splitlines()) == 1,
              f"{name}: no descriptor, NOTES.txt says why: {notes[:200]}")
    got = descriptor(chart, {**ROUTES, **OWN_LOGOUT}, td)
    check(addresses(got) == ("https://horizon.cloud.test/auth/switch/{project}/", "https://console.test/out"),
          "an address set in the contract is published as given, the receiver off")
    planted = Path(td) / "planted"
    shutil.copytree(chart, planted)
    f = planted / "templates/_blueprint-descriptor.tpl"
    rule = 'ne (toString $node) "true"'
    check(f.read_text().count(rule) == 1, "planted: the receiver rule is found")
    f.write_text(f.read_text().replace(rule, "false"))
    leaks = [name for name, values, *why in held_back if "receiver" in name and render(planted, values, td)[0] is not None]
    check(len(leaks) == sum("receiver" in name for name, *_ in held_back), f"planted: without the receiver rule every such case is noticed: {leaks}")
    for value in ("http://horizon.own.test", "https://horizon.own.test/x", "https://horizon.own.test//", "https://horizon",
                  "https://u:p@horizon.own.test", "https://horizon.own.test:8443", "https://horizon.own.test?x", "horizon.own.test",
                  "https://horizon.own.test\n", "https://horizon.own.test\nx: y", 'https://horizon.own.test"', "https://horizon.own.test'",
                  "https://{x}.own.test", " https://horizon.own.test", "https://-horizon.own.test"):
        vf = Path(td) / "refused.yaml"
        vf.write_text(yaml.safe_dump({**external, "console": {"horizonUrl": value}}))
        r = subprocess.run(["helm", "template", "o", str(chart), "--values", str(vf)], capture_output=True, text=True)
        check(r.returncode != 0 and "horizonUrl" in r.stderr, f"refused, naming the setting: {value!r}")

    print("one section alone:")
    schema = json.loads((CHART / "values.schema.json").read_text())["properties"]["blueprintContract"]
    check("required" not in schema, "the schema asks for no section")
    plain = descriptor(chart, external, td)
    for sent in ({"category": "network"}, {"category": "network", "subcategory": "change"},
                 {"category": "network", "subcategory": "change", "routing": {"defaultPriority": "high"}}):
        want = copy.deepcopy(plain)
        want["ticketing"].update({k: v for k, v in sent.items() if k != "routing"})
        want["ticketing"]["routing"].update(sent.get("routing") or {})
        got = descriptor(chart, {**external, "blueprintContract": {"ticketing": sent}}, td)
        rc, out = validate(binary, got, td)
        check(got == want and got["ticketing"]["routing"]["queue"] == queue and rc == 0,
              f"ticketing {sorted(sent)} alone: complete, the rest the chart's, accepted: {out}")

    print("a value emptied:")

    def paths(node, path=()):
        for key, value in (node.items() if isinstance(node, dict) else ()):
            yield path + (key,)
            yield from paths(value, path + (key,))

    # capabilities are generated and refused when set. Refused render, no descriptor or a complete one: all are right.
    swept = [p for p in [(), *paths({k: v for k, v in stanza.items() if k != "capabilities"})]]
    outcome = {"refused": 0, "none": 0, "complete": 0}
    wrong = []
    for path in swept:
        for section in ({}, None):
            if section is None and not path:
                tree = None
            else:
                tree = {}
                node = tree
                for part in path[:-1]:
                    node = node.setdefault(part, {})
                if path:
                    node[path[-1]] = section
            vf = Path(td) / "emptied.yaml"
            vf.write_text(yaml.safe_dump({**external, "blueprintContract": tree}))
            r = subprocess.run(["helm", "template", "o", str(chart), "--namespace", "openstack-system", "--values", str(vf)],
                               capture_output=True, text=True)
            if r.returncode:
                outcome["refused"] += 1
                continue
            found = [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict) and d.get("kind") == "ConfigMap"
                     and (d["metadata"].get("labels") or {}).get("krateo.io/blueprint-descriptor") == "true"]
            if not found:
                outcome["none"] += 1
                continue
            rc, out = validate(binary, yaml.safe_load(found[0]["data"]["blueprintContract.yaml"]), td)
            if rc == 0:
                outcome["complete"] += 1
            else:
                wrong.append(f"{'.'.join(path) or 'the whole'} {section}: {out[:160]}")
    check(len(swept) > 30 and all(outcome.values()) and not wrong, f"{len(swept)} paths, null and {{}}: {outcome}, wrong: {wrong}")

print(f"\n{len(bad)} problem(s)" if bad else "\nthe stanza is complete and the descriptor is published whole, with the installation's addresses, or not at all")
sys.exit(1 if bad else 0)
