#!/usr/bin/env python3
"""The umbrella's Marketplace annotations (krateo-blueprints/charts PUBLISHING.md rules 17-21).

    hack/validate-outcome-annotations.py [repo-root]

blueprints/openstack/chart/Chart.yaml is the one outcome here: krateo.io/kind outcome, krateo.io/category one of the closed
vocabulary, krateo.io/maturity alpha, beta or stable, no authored krateo.io/creates (the publish step stamps it), and
krateo.io/requires-crd exactly the CRDs templates/credentials.yaml refuses the default install without. The component charts
and the capabilities chart are not outcomes and must not carry the kind. Fails on a missing file or key, so it never passes
without reading them.
"""
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable")
    sys.exit(2)

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
CATEGORIES = {"virtual-machine", "kubernetes-cluster", "database", "storage", "network", "environment"}
MATURITY = {"alpha", "beta", "stable"}
problems = []

chart = ROOT / "blueprints/openstack/chart/Chart.yaml"
cred = ROOT / "blueprints/openstack/chart/templates/credentials.yaml"
for f in (chart, cred):
    if not f.is_file():
        print("FAILED MEASUREMENT: %s does not exist" % f)
        sys.exit(2)
ann = (yaml.safe_load(chart.read_text()) or {}).get("annotations") or {}
if ann.get("krateo.io/kind") != "outcome":
    problems.append("krateo.io/kind must be outcome, is %r" % ann.get("krateo.io/kind"))
if ann.get("krateo.io/category") not in CATEGORIES:
    problems.append("krateo.io/category %r is not one of %s" % (ann.get("krateo.io/category"), sorted(CATEGORIES)))
if ann.get("krateo.io/maturity") not in MATURITY:
    problems.append("krateo.io/maturity %r is not one of %s" % (ann.get("krateo.io/maturity"), sorted(MATURITY)))
if "krateo.io/creates" in ann:
    problems.append("krateo.io/creates is written by the publish step and must not be authored")

# the CRDs the default install is refused without, read from the template's own list
text = cred.read_text()
needed = set(re.findall(r'"((?:[a-z]+\.)+[a-z-]+\.io)"', re.search(r"\$needed := list([^\n]*)", text).group(1)))
needed |= set(re.findall(r'append \$needed "([^"]+)"', text))
have = {c.strip() for c in str(ann.get("krateo.io/requires-crd", "")).split(",") if c.strip()}
if not needed:
    print("FAILED MEASUREMENT: no required CRD found in credentials.yaml")
    sys.exit(2)
if have != needed:
    problems.append("krateo.io/requires-crd is %s, credentials.yaml refuses the install without %s" % (sorted(have), sorted(needed)))
if not re.match(r"^[>=<~^ .0-9,]+$", str(ann.get("krateo.io/requires-core-provider", ""))):
    problems.append("krateo.io/requires-core-provider is not a version range: %r" % ann.get("krateo.io/requires-core-provider"))

for c in sorted((ROOT / "blueprints").glob("*/chart/Chart.yaml")):
    if c.parts[-3] == "openstack":
        continue
    a = (yaml.safe_load(c.read_text()) or {}).get("annotations") or {}
    if a.get("krateo.io/kind") == "outcome":
        problems.append("%s is marked an outcome; only the umbrella is" % c.relative_to(ROOT))

if problems:
    print("outcome annotations: FAIL")
    for p in problems:
        print("  - " + p)
    sys.exit(1)
print("outcome annotations: OK -- outcome, %s, %s; requires-crd = the %d CRDs credentials.yaml needs" % (ann["krateo.io/category"], ann["krateo.io/maturity"], len(needed)))
