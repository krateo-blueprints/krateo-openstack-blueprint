#!/usr/bin/env python3
"""The blueprintContract stanza is complete, and the descriptor names this installation's own addresses.

0.3.76 to 0.3.79 were published without `capabilities` and `ticketing.routing.queue`, which contract v2 requires, and
their descriptor pointed at skyline.openstack.example.com on every installation: right in form, wrong in fact. The
contract's own validator (krateo-platformops/blueprint-contract) is the authority on the form; this checks what was missed.

  1. values.yaml holds every section contract v2 requires, and a well-formed ticketing.routing.queue;
  2. no capability asks for a verb outside the contract's list;
  3. with publicEndpoints on, no descriptor address is a placeholder and each is on the installation's domain;
  4. an address set by the deployment is published unchanged, and console.url wins for the deep link;
  5. without a public address the descriptor is the stanza, unchanged (the positive control of 3);
  6. without Horizon, Keystone's address is still the installation's, the deep link is Skyline's when it is public, and
     what only Horizon serves keeps its placeholder; with a Skyline that is not public, only Keystone's address is replaced.

Usage: hack/validate-blueprint-contract.py [repo-root]
"""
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
bad = []


def check(ok, text):
    print(f"  {'ok ' if ok else 'BAD'} {text}")
    if not ok:
        bad.append(text)


def descriptor(chart, values, td):
    vf = Path(td) / "v.yaml"
    vf.write_text(yaml.safe_dump(values))
    r = subprocess.run(["helm", "template", "o", str(chart), "--namespace", "openstack-system", "--values", str(vf)],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"FAILED MEASUREMENT: the umbrella does not render with {values}: {r.stderr[:1500]}")
    found = [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict) and d.get("kind") == "ConfigMap"
             and (d["metadata"].get("labels") or {}).get("krateo.io/blueprint-descriptor") == "true"]
    if len(found) != 1:
        sys.exit(f"FAILED MEASUREMENT: {len(found)} descriptor ConfigMaps rendered, want 1")
    return yaml.safe_load(found[0]["data"]["blueprintContract.yaml"])


def addresses(c):
    s = c["sso"]
    return s["deepLink"]["urlTemplate"], s["deepLink"]["preRedirect"]["endpoint"], s["logout"]["backchannelLogoutUrl"]


stanza = yaml.safe_load((CHART / "values.yaml").read_text())["blueprintContract"]
print("values.yaml, blueprintContract:")
for key in REQUIRED:
    check(bool(stanza.get(key)), f"{key} is set")
queue = ((stanza.get("ticketing") or {}).get("routing") or {}).get("queue") or ""
check(bool(re.fullmatch(r"[a-z0-9_-]{1,63}", queue)), f"ticketing.routing.queue is well formed: {queue!r}")
verbs = {v for c in stanza.get("capabilities") or [] for r in c["rules"] for v in r["verbs"]}
check(bool(verbs) and verbs <= VERBS, f"capabilities use the contract's verbs only: {sorted(verbs)}")

with tempfile.TemporaryDirectory() as td:
    chart = Path(td) / "chart"
    shutil.copytree(CHART, chart)
    for f in ("Chart.yaml", "values.yaml", "values.schema.json"):
        p = chart / f
        p.write_text(p.read_text().replace("CHART_VERSION", "0.0.0-validate"))
    if (ROOT / "charts/helm-toolkit").is_dir():
        shutil.copytree(ROOT / "charts/helm-toolkit", chart / "charts/helm-toolkit", dirs_exist_ok=True)

    print("descriptor:")
    check(descriptor(chart, {}, td) == stanza, "without public addresses it is the stanza, unchanged")
    got = addresses(descriptor(chart, PUBLIC, td))
    want = ("https://horizon.cloud.test/auth/switch/{project}/", "https://keystone.cloud.test/v3/auth/tokens",
            "https://horizon.cloud.test/auth/backchannel-logout/")
    check(got == want, f"with public addresses: {got}")
    got = addresses(descriptor(chart, {**PUBLIC, "console": {"url": "https://console.test/x"}}, td))
    check(got == ("https://console.test/x",) + want[1:], f"console.url wins for the deep link: {got[0]}")
    own = {"sso": {"deepLink": {"urlTemplate": "https://own.test/{project}"},
                   "logout": {"backchannelLogoutUrl": "https://notexample.com/out"}}}
    got = addresses(descriptor(chart, {**PUBLIC, "blueprintContract": own}, td))
    check(got == ("https://own.test/{project}", want[1], "https://notexample.com/out"), f"a deployment's own addresses stay: {got}")
    stock = addresses(stanza)
    got = addresses(descriptor(chart, {**PUBLIC, "enabled": ["keystone", "skyline"]}, td))
    check(got == (stock[0], want[1], stock[2]), f"with a Skyline that is not public and no Horizon: {got}")
    public_skyline = {"publicEndpoints": dict(PUBLIC["publicEndpoints"], skyline={"enabled": True})}
    got = addresses(descriptor(chart, {**public_skyline, "enabled": ["keystone", "skyline"]}, td))
    check(got == ("https://skyline.cloud.test/", want[1], stock[2]), f"with Skyline and no Horizon: {got}")
    got = addresses(descriptor(chart, {**PUBLIC, "enabled": ["keystone"]}, td))
    check(got == (stock[0], want[1], stock[2]), f"with neither dashboard: {got}")

print(f"\n{len(bad)} problem(s)" if bad else "\nthe stanza is complete and the descriptor's addresses are the installation's")
sys.exit(1 if bad else 0)
