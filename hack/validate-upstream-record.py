#!/usr/bin/env python3
"""Every vendored chart records the upstream commit it stands on.

    hack/validate-upstream-record.py [repo-root] [--selftest]

hack/revendor.py can only merge a chart whose base commit is known. For the charts imported before this gate the base had to
be worked out afterwards, by comparing the import with every upstream commit; for some it is only the nearest one. So:

  1. every blueprints/<name>/chart and charts/helm-toolkit has hack/upstream.d/<name>.yaml, except the charts in OWN, which
     have no upstream; and every record names a chart that exists;
  2. a record has chart, upstream, commit (40 hex digits), date and basis: `exact` (the import equals that commit), `nearest`
     (it does not; the closest one) or `merged` (hack/revendor.py brought it there). Decisions carry a why;
  3. a chart marked `merged` stands on hack/upstream-target.yaml's commit or on an earlier target: its date is not later;
  4. no vendored chart holds a conflict marker;
  5. a helper helm-toolkit keeps only for charts that have not moved (`transition`) exists and still has a caller outside
     helm-toolkit. When the last caller has gone, so must the helper.

Fails when PyYAML is missing or when there is nothing to check (no input is not a pass).
"""
import fnmatch
import pathlib
import re
import sys
import tempfile

try:
    import yaml
except ImportError:
    sys.exit("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")

OWN = {"openstack", "openstack-monitoring"}
REQUIRED = {"chart", "upstream", "commit", "date", "basis"}
OPTIONAL = {"values", "drop", "transition"}
MARKER = re.compile(r"^(<{7}|\|{7}|>{7}) ", re.M)


def read(path):
    try:
        d = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        return None, str(e).splitlines()[0]
    return (d, None) if isinstance(d, dict) else (None, "not a mapping")


def undecided(entries, forms):
    """Entries without path and why, or without exactly one of `forms`."""
    for e in entries or []:
        if not isinstance(e, dict) or not e.get("path") or not e.get("why") or (forms and len(forms & set(e)) != 1) \
                or set(e) - {"path", "why"} - forms or ("take" in e and e["take"] not in ("ours", "theirs", "absent")):
            yield e


def check(root):
    problems = []
    charts = {p.parent.parent.name: p.parent for p in sorted(root.glob("blueprints/*/chart/Chart.yaml"))}
    toolkit = root / "charts/helm-toolkit"
    if (toolkit / "Chart.yaml").is_file():
        charts["helm-toolkit"] = toolkit
    records = sorted((root / "hack/upstream.d").glob("*"))
    if not charts or not records:
        return ["FAILED MEASUREMENT: no chart or no record found"], 0
    target, bad = read(root / "hack/upstream-target.yaml")
    if bad or not re.fullmatch(r"[0-9a-f]{40}", str(target.get("commit"))) or not isinstance(target.get("date"), str):
        return [f"hack/upstream-target.yaml: {bad or 'commit must be 40 hex digits and date a quoted string'}"], 0
    problems += [f"hack/upstream-target.yaml: a decision needs path, why and one of take, value: {e}"
                 for e in undecided(target.get("values"), {"take", "value"})]
    shared = target.get("drop") or []
    problems += [f"hack/upstream-target.yaml: a dropped file needs path and why: {e}" for e in undecided(shared, set())]

    for name in sorted(set(charts) - OWN - {r.stem for r in records}):
        problems.append(f"{charts[name].relative_to(root)}: no hack/upstream.d/{name}.yaml says which openstack-helm commit it comes "
                        f"from (a chart of our own belongs in OWN)")
    for f in records:
        rel = f.relative_to(root)
        r, bad = read(f)
        if f.suffix != ".yaml" or bad:
            problems.append(f"{rel}: {bad or 'not a .yaml file'}")
            continue
        if f.stem in OWN or f.stem not in charts:
            problems.append(f"{rel}: there is no vendored chart {f.stem}")
            continue
        if not REQUIRED <= set(r) or set(r) - REQUIRED - OPTIONAL:
            problems.append(f"{rel}: needs {sorted(REQUIRED)} and allows {sorted(OPTIONAL)}, has {sorted(r)}")
            continue
        chart = charts[f.stem]
        if r["chart"] != str(chart.relative_to(root)):
            problems.append(f"{rel}: chart is {r['chart']!r}, not {str(chart.relative_to(root))!r}")
        if not re.fullmatch(r"[0-9a-f]{40}", str(r["commit"])):
            problems.append(f"{rel}: commit {r['commit']!r} is not a full commit id")
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", str(r["date"])) or not isinstance(r["date"], str):
            problems.append(f"{rel}: date {r['date']!r} is not a quoted YYYY-MM-DD")
        elif r["basis"] == "merged" and (r["date"] > target["date"]
                                         or (r["date"] == target["date"] and r["commit"] != target["commit"])):
            problems.append(f"{rel}: merged to a commit that hack/upstream-target.yaml does not name")
        if r["basis"] not in ("exact", "nearest", "merged"):
            problems.append(f"{rel}: basis {r['basis']!r} is none of exact, nearest, merged")
        problems += [f"{rel}: a decision needs path, why and one of take, value: {e}"
                     for e in undecided(r.get("values"), {"take", "value"})]
        problems += [f"{rel}: a dropped file needs path and why: {e}" for e in undecided(r.get("drop"), set())]
        for p in sorted(p for p in chart.rglob("*") if p.is_file() and "charts" not in p.relative_to(chart).parts[:1]):
            if MARKER.search(p.read_text(errors="replace")):
                problems.append(f"{p.relative_to(root)}: holds a conflict marker")
            if r["basis"] == "merged" and any(isinstance(d, dict) and fnmatch.fnmatchcase(str(p.relative_to(chart)), str(d.get("path")))
                                              for d in shared + (r.get("drop") or [])):
                problems.append(f"{p.relative_to(root)}: listed under drop, and still there")
        for helper in r.get("transition") or []:
            own = [p for p in chart.rglob("*.tpl") if f'define "{helper}"' in p.read_text()]
            callers = [p for q in root.glob("blueprints/*/chart/templates") for p in q.rglob("*")
                       if p.is_file() and f'"{helper}"' in p.read_text(errors="replace")]
            if not own:
                problems.append(f"{rel}: {helper} is listed under transition and is not defined")
            elif not callers:
                problems.append(f"{rel}: no chart calls {helper} any more; remove it from "
                                f"{own[0].relative_to(root)} and from this list")
    return problems, len(records)


def selftest():
    good = {"hack/upstream-target.yaml": f'commit: {"a" * 40}\ndate: "2026-12-30"\n',
            "charts/helm-toolkit/Chart.yaml": "name: helm-toolkit\n",
            "charts/helm-toolkit/templates/_i.tpl": '{{- define "t.i" }}{{ end }}',
            "hack/upstream.d/helm-toolkit.yaml": f'chart: charts/helm-toolkit\nupstream: helm-toolkit\ncommit: {"a" * 40}\n'
                                                 'date: "2026-12-30"\nbasis: merged\ntransition:\n  - t.i\n',
            "blueprints/x/chart/Chart.yaml": "name: x\n",
            "blueprints/x/chart/templates/i.yaml": '{{ include "t.i" . }}\n',
            "hack/upstream.d/x.yaml": f'chart: blueprints/x/chart\nupstream: x\ncommit: {"b" * 40}\ndate: "2026-05-27"\n'
                                      'basis: nearest\nvalues:\n  - path: a.*\n    take: ours\n    why: w\n'}
    x = "hack/upstream.d/x.yaml"
    cases = [("the good case", {}, None),
             ("no record", {x: None}, "no hack/upstream.d/x.yaml"),
             ("a short commit", {x: good[x].replace("b" * 40, "b" * 9)}, "not a full commit id"),
             ("no commit", {x: good[x].replace(f'commit: {"b" * 40}\n', "")}, "needs"),
             ("a wrong basis", {x: good[x].replace("nearest", "probably")}, "is none of"),
             ("a decision without a reason", {x: good[x].replace("    why: w\n", "")}, "a decision needs"),
             ("merged to an unknown commit", {x: good[x].replace("nearest", "merged").replace("2026-05-27", "2026-12-30")},
              "does not name"),
             ("a record without a chart", {"hack/upstream.d/y.yaml": good[x]}, "no vendored chart y"),
             ("a conflict marker", {"blueprints/x/chart/templates/i.yaml": '<<<<<<< ours\n{{ include "t.i" . }}\n'}, "conflict marker"),
             ("a helper nobody calls", {"blueprints/x/chart/templates/i.yaml": "a: 1\n"}, "no chart calls t.i"),
             ("a helper that is gone", {"charts/helm-toolkit/templates/_i.tpl": ""}, "is not defined"),
             ("a dropped file that is there", {
                 "hack/upstream-target.yaml": good["hack/upstream-target.yaml"] + "drop:\n  - path: templates/_i.*\n    why: w\n"},
              "and still there"),
             ("nothing there", dict.fromkeys(good), "FAILED MEASUREMENT")]
    for what, change, want in cases:
        with tempfile.TemporaryDirectory() as d:
            for path, text in {**good, **change}.items():
                if text is not None:
                    p = pathlib.Path(d, path)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(text)
            got, _ = check(pathlib.Path(d))
        if (want is None and got) or (want and not any(want in g for g in got)):
            sys.exit(f"selftest: {what}: expected {want!r}, got {got}")
    print(f"selftest: {len(cases)} cases, each refused for its own reason or passed")


def main():
    args = [a for a in sys.argv[1:] if a != "--selftest"]
    if len(args) != len(sys.argv) - 1:
        selftest()
    problems, n = check(pathlib.Path(args[0] if args else ".").resolve())
    if problems:
        print("Upstream records:\n" + "\n".join(f"  - {p}" for p in problems))
        return 1
    print(f"OK: {n} vendored charts record the upstream commit they stand on, and none holds a conflict")
    return 0


if __name__ == "__main__":
    sys.exit(main())
