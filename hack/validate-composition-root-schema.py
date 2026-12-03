#!/usr/bin/env python3
"""A chart the installer installs as a Composition with no values must accept an empty CR.

    python3 hack/validate-composition-root-schema.py [root]

The installer builds the CR from componentValues and declares none for these charts, so the spec
is {}. The CRD is generated from values.schema.json and does not carry values.yaml's defaults, so
a `required` the defaults would satisfy refuses the empty CR (installer#1097). For every chart in
hack/composition-root-charts.yaml this asserts:
  1. {} validates against values.schema.json;
  2. the declared partial override validates;
  3. `helm template` with no -f renders;
  4. each declared blanking override is REFUSED by helm template, with the declared sentence
     (completeness is a render-time check on the merged values).
An empty list, a missing chart or a missing validator library fails: nothing measured is not a pass.
Requires: pyyaml, jsonschema, helm.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import jsonschema
    import yaml
except ImportError as e:
    sys.exit(f"FAIL: cannot measure, missing {e.name}: pip install pyyaml jsonschema")


def stage(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    for f in ("Chart.yaml", "values.yaml", "values.schema.json"):
        p = dst / f
        if p.is_file():
            p.write_text(p.read_text().replace("CHART_VERSION", "0.0.0-validate"))
    return dst


def helm(chart: Path, *extra):
    return subprocess.run(["helm", "template", "x", str(chart), *extra], capture_output=True, text=True)


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    listing = yaml.safe_load((root / "hack" / "composition-root-charts.yaml").read_text()) or {}
    charts = listing.get("charts") or []
    if not charts:
        sys.exit("FAIL: hack/composition-root-charts.yaml lists no chart; nothing measured is not a pass")
    bad = []
    with tempfile.TemporaryDirectory() as tdn:
        for n, entry in enumerate(charts):
            path = entry["path"]
            src = root / path
            if not (src / "values.schema.json").is_file():
                bad.append(f"{path}: no values.schema.json")
                continue
            schema = json.loads((src / "values.schema.json").read_text().replace("CHART_VERSION", "0.0.0-validate"))
            validator = jsonschema.Draft7Validator(schema)
            print(f"{path}:")

            def check(label, ok, detail=""):
                print(f"  {'ok  ' if ok else 'FAIL'} {label}{(': ' + detail) if detail and not ok else ''}")
                if not ok:
                    bad.append(f"{path}: {label}: {detail}")

            errs = sorted(e.message for e in validator.iter_errors({}))
            check("{} validates against values.schema.json", not errs, "; ".join(errs))
            partial = entry.get("partialOverride")
            if not partial:
                check("a partialOverride is declared", False, "declare one real field")
            else:
                errs = sorted(e.message for e in validator.iter_errors(partial))
                check(f"partial override {json.dumps(partial)} validates", not errs, "; ".join(errs))

            staged = stage(src, Path(tdn) / f"c{n}")
            r = helm(staged)
            check("helm template with no -f renders", r.returncode == 0 and "kind:" in r.stdout,
                  (r.stderr or "rendered nothing").strip()[:300])
            blanked = entry.get("blankedOverrides") or []
            if not blanked:
                check("a blankedOverrides case is declared", False, "declare one")
            for b in blanked:
                r = helm(staged, "--set", b["set"])
                refused = r.returncode != 0 and b["message"] in r.stderr
                check(f"helm template --set {b['set']} is refused with \"{b['message']}\"", refused,
                      f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    if bad:
        print("\nFAIL:\n  " + "\n  ".join(bad))
        return 1
    print("\nok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
