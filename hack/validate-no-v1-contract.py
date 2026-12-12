#!/usr/bin/env python3
"""No chart still speaks blueprint contract v1: no `serviceContract`, `service-descriptor` or `cmp-service`.

    hack/validate-no-v1-contract.py [repo-root]

The contract moved to v2 in 0.3.76 (#511): values key `blueprintContract`, descriptor ConfigMap
`<name>-blueprint-descriptor` with label `krateo.io/blueprint-descriptor`, CompositionDefinition label
`krateo.io/blueprint-contract`. The validator of the contract rejects a document that carries both
generations, and the platform reads v1 only during a migration window, so a leftover v1 name in a chart is a
descriptor that is read as the wrong generation or not at all.

Scans the git-TRACKED files of every chart's templates, files, values.yaml and values.schema.json, and the blueprint's compositiondefinition.yaml, under blueprints/ (not a vendored charts/
subdirectory), including the per-cluster chart and its generated files. A line may still name a retired v1 token
only if the same line says it is retired (the comments that explain why the render ignores a Composition's stored
`serviceContract` block); anything else fails.

It also fails when it scans nothing, or does not scan the files this change moves: a gate with no input is not a
pass, and a gate that quietly stops seeing the umbrella reads as a clean umbrella.
"""
import re
import subprocess
import sys
from pathlib import Path

TOKENS = re.compile(r"serviceContract|service-descriptor|service-contract|cmp-service")
MUST_SCAN = (
    "blueprints/openstack/chart/values.yaml",
    "blueprints/openstack/chart/values.schema.json",
    "blueprints/openstack/chart/templates/blueprint-descriptor.yaml",
    "blueprints/openstack/chart/templates/_capabilities.tpl",
    "blueprints/openstack/compositiondefinition.yaml",
    "blueprints/openstack/chart/files/capabilities.yaml",
    "blueprints/openstack/capabilities/values.yaml",
    "blueprints/openstack/capabilities/values.schema.json",
    "blueprints/openstack/capabilities/templates/_capabilities.tpl",
)


def tracked(root: Path) -> set:
    """Repo-relative paths git tracks under root. A generated or untracked file (a __pycache__/*.pyc that an
    earlier gate of the same job wrote beside a chart's files/) is never the chart's content, so the scan is
    limited to tracked files. Without git there is no way to tell them apart, and falling back to the filesystem
    would read the artifacts: that is a failed measurement, not a pass."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "blueprints"],
                           capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"FAILED MEASUREMENT: cannot list the tracked files of {root} with git ({e}); the scan is limited "
              "to tracked files and will not fall back to the filesystem")
        sys.exit(2)
    return {n.decode("utf-8", "surrogateescape") for n in r.stdout.split(b"\0") if n}


def scan_set(root: Path) -> list:
    keep = tracked(root)
    return [p for p in _candidates(root) if str(p.relative_to(root)) in keep]


def _candidates(root: Path) -> list:
    out = []
    for chart in sorted(root.glob("blueprints/**/Chart.yaml")):
        d = chart.parent
        if "charts" in d.relative_to(root).parts[:-1]:
            continue                              # a vendored subchart
        for f in ("values.yaml", "values.schema.json"):
            if (d / f).is_file():
                out.append(d / f)
        # The blueprint's CompositionDefinition sits one level above its chart; it is where the v1 label
        # `krateo.io/cmp-service` and the version annotations lived.
        if (d.parent / "compositiondefinition.yaml").is_file():
            out.append(d.parent / "compositiondefinition.yaml") if (d.parent / "compositiondefinition.yaml") not in out else None
        for sub in ("templates", "files"):
            out += sorted(p for p in (d / sub).rglob("*") if p.is_file()) if (d / sub).is_dir() else []
    return out


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    files = scan_set(root)
    rels = {str(f.relative_to(root)) for f in files}
    bad = []
    if not files:
        print("FAILED MEASUREMENT: no chart file under blueprints/ was scanned; the gate is looking in the "
              "wrong place, and finding nothing is not a pass")
        return 2
    for m in MUST_SCAN:
        if m not in rels:
            bad.append(f"{m} was not scanned (missing, or the scan no longer reaches it)")
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            bad.append(f"{f.relative_to(root)}: not UTF-8 text, cannot be scanned")
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if TOKENS.search(line) and "retired" not in line.lower():
                bad.append(f"{f.relative_to(root)}:{n}: {line.strip()[:140]}")
    print(f"scanned {len(files)} files under blueprints/")
    if bad:
        print(f"LEFTOVER CONTRACT v1 NAMES: {len(bad)}")
        for b in bad:
            print(f"  {b}")
        print("Use blueprintContract / blueprint / <name>-blueprint-descriptor / krateo.io/blueprint-descriptor / "
              "krateo.io/blueprint-contract. A comment explaining the retired key must say `retired` on the same line.")
        return 1
    print("no chart carries a contract v1 name")
    return 0


if __name__ == "__main__":
    sys.exit(main())
