#!/usr/bin/env python3
"""Horizon's memcached client has a connect and a read time limit, and tries a server it left out again after seconds.

Without OPTIONS, Django's PyMemcacheCache leaves pymemcache's connect_timeout and timeout at None, and a request waits for
memcached as long as the kernel does. Without dead_timeout a server left
out for failing stays out for 60 s. This renders the chart and EXECUTES the CACHES block of local_settings:

  1. by default all three are there and above 0;
  2. a fraction of a second and a whole number arrive as set;
  3. another cache_backend gets no OPTIONS (it may not know these names);
  4. 0, a negative number, text and a removed value are refused at render time;
  5. planted fault: with the OPTIONS block, or only its dead_timeout line, cut out of a copy of values.yaml,
     check 1 must report it.

Usage: hack/validate-horizon-cache-timeouts.py [repo-root]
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
KEYS = ("cache_connect_timeout", "cache_timeout", "cache_dead_timeout")
OPTIONS = ("connect_timeout", "timeout", "dead_timeout")


def render(chart, config, td):
    vf = Path(td) / "v.yaml"
    vf.write_text(yaml.safe_dump({"conf": {"horizon": {"local_settings": {"config": config}}}}))
    return subprocess.run(["helm", "template", "h", str(chart), "--namespace", "openstack", "--values", str(vf)],
                          capture_output=True, text=True)


def caches(chart, config, td):
    """CACHES['default'] as Python reads it from the rendered local_settings."""
    r = render(chart, config, td)
    if r.returncode:
        sys.exit(f"FAILED MEASUREMENT: the horizon chart does not render with {config}: {r.stderr[:1500]}")
    texts = [base64.b64decode(d["data"]["local_settings"]).decode() for d in yaml.safe_load_all(r.stdout)
             if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
    if len(texts) != 1:
        sys.exit(f"FAILED MEASUREMENT: {len(texts)} Secrets carry local_settings, want 1")
    blocks = re.findall(r"^CACHES = \{\n.*?^\}\n", texts[0], re.M | re.S)
    if len(blocks) != 1:
        sys.exit(f"FAILED MEASUREMENT: {len(blocks)} CACHES blocks in local_settings, want 1")
    out = {}
    exec(blocks[0], {}, out)
    return out["CACHES"]["default"]


def limited(default):
    opts = default.get("OPTIONS") or {}
    return all(type(opts.get(k)) in (int, float) and opts[k] > 0 for k in OPTIONS)


bad = 0


def check(ok, what):
    global bad
    bad += not ok
    print(f"  {'ok ' if ok else 'BAD'} {what}")


with tempfile.TemporaryDirectory() as td:
    chart = Path(td) / "chart"
    shutil.copytree(ROOT / "blueprints/horizon/chart", chart)
    for f in ("Chart.yaml", "values.yaml", "values.schema.json"):
        if (chart / f).is_file():
            (chart / f).write_text((chart / f).read_text().replace("CHART_VERSION", "0.0.0-validate"))
    shutil.copytree(ROOT / "charts/helm-toolkit", chart / "charts/helm-toolkit", dirs_exist_ok=True)

    got = caches(chart, {}, td)
    check(limited(got), f"by default all three limits are set: {got.get('OPTIONS')}")
    got = caches(chart, {"cache_connect_timeout": 0.5, "cache_timeout": 7, "cache_dead_timeout": 9}, td)
    check(got.get("OPTIONS") == {"connect_timeout": 0.5, "timeout": 7, "dead_timeout": 9}, f"0.5, 7 and 9 arrive as set: {got.get('OPTIONS')}")
    other = "django.core.cache.backends.locmem.LocMemCache"
    got = caches(chart, {"cache_backend": other}, td)
    check(got["BACKEND"] == other and "OPTIONS" not in got, f"another backend gets no OPTIONS: {sorted(got)}")
    for key in KEYS:
        for value in (0, -1, "3", None):
            r = render(chart, {key: value}, td)
            check(r.returncode != 0 and key in r.stderr, f"{key}: {value!r} is refused")

    values = (chart / "values.yaml").read_text()
    faults = (("OPTIONS cut out", r"\\n\s*'OPTIONS': \{\\n\s*'connect_timeout'.*?\\n\s*\},"),
              ("dead_timeout cut out", r"\\n\s*'dead_timeout': \{\{.*?\}\},"))
    for name, pattern in faults:
        faulty, n = re.subn(pattern, "", values, flags=re.S)
        if n != 1:
            sys.exit(f"FAILED MEASUREMENT: the fault '{name}' could not be planted ({n} matches in values.yaml)")
        (chart / "values.yaml").write_text(faulty)
        got = caches(chart, {}, td)
        check(not limited(got), f"planted fault ({name}) is seen: {got.get('OPTIONS')}")

print(f"\n{bad} problem(s)" if bad else "\nHorizon's memcached client is limited in time")
sys.exit(1 if bad else 0)
