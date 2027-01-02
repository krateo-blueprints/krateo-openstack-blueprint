#!/usr/bin/env python3
"""Every Python script we ship into a container must compile without warnings.

Found the hard way: the keystone fernet init container logged

    /tmp/fernet-manage.py:115: SyntaxWarning: invalid escape sequence '\\d'
      and re.match("^\\d+$", name)]

`"^\\d+$"` should be a raw string. Harmless today, but the warning has been escalating across
Python releases and eventually becomes an error -- at which point a probe or a setup job stops
running, in a container, at install time, where nobody is reading warnings.

**Checks the RENDERED script, not the template.** The templates are not Python: they contain Go
template directives, and no textual substitution makes them parseable in every context. A first
attempt replaced `{{ ... }}` with `""`, which turns `log.{{ .Values.x }}` into `log.""` -- and
duly reported three SyntaxErrors in scripts that demonstrably run. All three were artifacts of
the check itself. So this renders each chart and pulls the scripts out of the ConfigMaps, which
is the text the interpreter actually sees.

Scripts under files/ are plain Python and are compiled directly.

**A function defined twice in one place fails too.** It compiles, and the second silently replaces the first. A merge with
upstream did this without a conflict: both sides had added a create_secret to fernet-manage.py, in different places and
with different arguments, and a fresh install could not create Keystone's keys while an update, which has them, worked.
"""
import ast
import pathlib
import shutil
import subprocess
import sys
import tempfile
import warnings

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gate_values  # noqa: E402

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
TOOLKIT = ROOT / "charts/helm-toolkit"


def render(chart: pathlib.Path) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp) / "chart"
        shutil.copytree(chart, work)
        cy = work / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
        if TOOLKIT.is_dir():
            (work / "charts").mkdir(exist_ok=True)
            shutil.copytree(TOOLKIT, work / "charts/helm-toolkit", dirs_exist_ok=True)
        out = subprocess.run(
            # kubeVersion is constrained in these charts; without --kube-version helm renders
            # nothing and a gate over an empty document set passes everything.
            # gate_values: cinder renders a refusal without what the umbrella delivers it.
            ["helm", "template", "gate", str(work), "--kube-version", "1.36.0", *gate_values.helm_args(work)],
            capture_output=True, text=True,
        )
        if out.returncode != 0:
            return ""
        return out.stdout


def defined_twice(body: str) -> list:
    """(name, line) of each function or class that replaces an earlier one directly in the same body. One in an if/else or a try is in another body, and a decorated one (a property's setter)
    is meant."""
    out = []
    for node in ast.walk(ast.parse(body)):
        seen = set()
        for d in getattr(node, "body", None) if isinstance(getattr(node, "body", None), list) else []:
            if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not d.decorator_list:
                if d.name in seen:
                    out.append((d.name, d.lineno))
                seen.add(d.name)
    return out


for _src, _want in (("def a(x, y):\n  pass\ndef b():\n  pass\ndef a(x):\n  pass\n", [("a", 5)]),
                    ("class C:\n  def a(self):\n    pass\n  def a(self):\n    pass\n", [("a", 4)]),
                    ("if x:\n  def a():\n    pass\nelse:\n  def a():\n    pass\n", []),
                    ("class C:\n  @property\n  def a(self):\n    pass\n  @a.setter\n  def a(self, v):\n    pass\n", []),
                    ("class C:\n  def a(self):\n    pass\nclass D:\n  def a(self):\n    pass\n", [])):
    if defined_twice(_src) != _want:
        print(f"FAILED MEASUREMENT: self-test: {defined_twice(_src)} is not {_want} for {_src!r}")
        sys.exit(2)


def check(name: str, body: str, origin: str, findings: list) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            compile(body, name, "exec")
        except SyntaxError as e:
            findings.append((origin, name, f"SyntaxError line {e.lineno}: {e.msg}"))
            return
        for item in caught:
            if issubclass(item.category, SyntaxWarning):
                findings.append((origin, name, f"{item.category.__name__} line {item.lineno}: {item.message}"))
        for twice, line in defined_twice(body):
            findings.append((origin, name, f"line {line}: {twice} is defined a second time and replaces the first"))


try:
    import yaml
except ImportError:
    # Exit 2, never 0. These four gates printed this line and exited 0 for weeks
    # (#120) -- the lint job was green on every run while nothing was measured,
    # including the gate written to protect the keystone fernet fix. #120 added
    # `pip install PyYAML` to the workflow, which made them run; it did not remove
    # the path that passes when they cannot. "Not measured" must not read as "fine".
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

charts = sorted(p for p in ROOT.glob("blueprints/*/chart") if p.is_dir())
if not charts:
    print(f"FAILED MEASUREMENT: no blueprints/*/chart under {ROOT}")
    sys.exit(2)

findings: list = []
checked = 0
rendered_charts = 0

for chart in charts:
    bp = chart.parent.name
    has_tpl = any((chart / "templates/bin").glob("*.py.tpl")) if (chart / "templates/bin").is_dir() else False
    files_py = sorted((chart / "files").glob("*.py")) if (chart / "files").is_dir() else []

    for f in files_py:
        check(f.name, f.read_text(errors="replace"), bp, findings)
        checked += 1

    if not has_tpl:
        continue
    out = render(chart)
    if not out:
        findings.append((bp, "<render>", "helm template failed, so its scripts were never checked"))
        continue
    rendered_charts += 1
    for doc in yaml.safe_load_all(out):
        if not doc or doc.get("kind") != "ConfigMap":
            continue
        for name, body in (doc.get("data") or {}).items():
            if name.endswith(".py") and isinstance(body, str):
                check(name, body, bp, findings)
                checked += 1

if checked == 0:
    print("FAILED MEASUREMENT: compiled 0 shipped python scripts -- a gate over nothing "
          "passes everything")
    sys.exit(2)

if findings:
    print(f"FAIL: {len(findings)} problem(s) in shipped python")
    for origin, name, msg in findings:
        print(f"  {origin}/{name}: {msg}")
    print()
    print("  A SyntaxWarning today is an error in a later Python. These run inside containers")
    print("  at install time, where nobody reads warnings. Use a raw string for regexes. Of two definitions keep one.")
    sys.exit(1)

print(f"OK: {checked} shipped python scripts compile without warnings "
      f"({rendered_charts} charts rendered)")
