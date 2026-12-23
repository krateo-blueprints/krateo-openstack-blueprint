#!/usr/bin/env python3
"""conf.horizon.local_settings.config.raw arrives in Horizon as the Python values it stands for.

The template wrote toJson into a Python file: `true` became the name `true`, a NameError, so Horizon did not start and a
boolean could only be given as 0 or 1. This renders the chart, takes the lines the raw block produces out of
local_settings and EXECUTES them.

  1. booleans, null, numbers, strings with quotes, newlines, <>& and non-ASCII, lists and maps come out equal;
  2. WEBSSO_USE_HTTP_REFERER is False by default, and a deployment can set it to true.

Usage: hack/validate-horizon-raw-settings.py [repo-root]
"""
import base64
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
SAMPLE = {"KR_TRUE": True, "KR_FALSE": False, "KR_NULL": None, "KR_INT": 7, "KR_FLOAT": 1.5,
          "KR_TEXT": "a \"quoted\" 'text' \\ <b>&\nsecond line è", "KR_LIST": [1, True, None, "x"], "KR_MAP": {"a": {"b": False}}}


def settings(chart, raw, td):
    """The names the raw block defines, by executing the end of the rendered local_settings, from the first raw name on."""
    vf = Path(td) / "v.yaml"
    vf.write_text(yaml.safe_dump({"conf": {"horizon": {"local_settings": {"config": {"raw": raw}}}}}))
    r = subprocess.run(["helm", "template", "h", str(chart), "--namespace", "openstack", "--values", str(vf)],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"FAILED MEASUREMENT: the horizon chart does not render: {r.stderr[:1500]}")
    texts = [base64.b64decode(d["data"]["local_settings"]).decode() for d in yaml.safe_load_all(r.stdout)
             if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
    if len(texts) != 1:
        sys.exit(f"FAILED MEASUREMENT: {len(texts)} Secrets carry local_settings, want 1")
    names = set(raw) | {"WEBSSO_USE_HTTP_REFERER"}
    lines = [l for l in texts[0].splitlines() if re.match(r"(%s) = " % "|".join(sorted(names)), l)]
    out = {}
    exec("\n".join(lines), {"__builtins__": __builtins__}, out)
    return out


bad = 0
with tempfile.TemporaryDirectory() as td:
    chart = Path(td) / "chart"
    shutil.copytree(ROOT / "blueprints/horizon/chart", chart)
    for f in ("Chart.yaml", "values.yaml", "values.schema.json"):
        if (chart / f).is_file():
            (chart / f).write_text((chart / f).read_text().replace("CHART_VERSION", "0.0.0-validate"))
    shutil.copytree(ROOT / "charts/helm-toolkit", chart / "charts/helm-toolkit", dirs_exist_ok=True)
    # Helm drops a null that a -f file sets over nothing, so the null is tested where it survives: inside a list.
    got = settings(chart, {k: v for k, v in SAMPLE.items() if v is not None}, td)
    for name, want in SAMPLE.items():
        if want is None:
            continue
        ok = name in got and got[name] == want and type(got[name]) is type(want)
        bad += not ok
        print(f"  {'ok ' if ok else 'BAD'} {name}: {got.get(name, 'MISSING')!r}")
    for raw, want in (({}, False), ({"WEBSSO_USE_HTTP_REFERER": True}, True), ({"WEBSSO_USE_HTTP_REFERER": 0}, 0)):
        value = settings(chart, raw, td).get("WEBSSO_USE_HTTP_REFERER", "MISSING")
        ok = value == want and value != "MISSING"
        bad += not ok
        print(f"  {'ok ' if ok else 'BAD'} WEBSSO_USE_HTTP_REFERER with raw {raw}: {value!r}")
print(f"\n{bad} problem(s)" if bad else "\nevery raw setting arrives as the Python value it stands for")
sys.exit(1 if bad else 0)
