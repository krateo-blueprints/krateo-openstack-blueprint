#!/usr/bin/env python3
"""A server console closes when its session time ends: the console proxies' nova.conf says so.

    hack/validate-console-session-limit.py [repo-root]

Nova's websocket proxy (nova/console/websocketproxy.py, behind nova-novncproxy, nova-spicehtml5proxy and
nova-serialproxy) closes an open connection at the token's expiry only when [consoleauth] enforce_session_timeout is
true; Nova's default is false.

  1. THE DEFAULT. For each console kind (novnc, spice, serial) nova is rendered with its own values: the proxy
     Deployment mounts nova.conf from a Secret, the proxy script reads that file, and that nova.conf sets
     [consoleauth] enforce_session_timeout = true.
  2. THE OVERRIDE. conf.nova.consoleauth.enforce_session_timeout: false reaches that nova.conf.
  3. THE PLANTED CASES. The check of 1 refuses the rendering of 2, and a rendering without any [consoleauth] value.

Fails when helm or PyYAML is missing, and when any part finds nothing to check.
"""
import base64
import configparser
import os
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
CHART = os.path.join(ROOT, "blueprints", "nova", "chart")
TOOLKIT = os.path.join(ROOT, "charts", "helm-toolkit")
KINDS = {"novnc": "novncproxy", "spice": "spiceproxy", "serial": "serialproxy"}
if shutil.which("helm") is None:
    print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
    sys.exit(2)


def stage(tmp):
    chart = os.path.join(tmp, "nova")
    shutil.copytree(CHART, chart)
    cy = os.path.join(chart, "Chart.yaml")
    with open(cy) as f:
        text = f.read()
    with open(cy, "w") as f:
        f.write(text.replace("CHART_VERSION", "0.0.0-gate"))
    shutil.copytree(TOOLKIT, os.path.join(chart, "charts", "helm-toolkit"))
    return chart


def render(chart, tmp, kind, consoleauth=None):
    values = {"console": {"console_kind": kind}, "manifests": {"deployment_" + KINDS[kind]: True}}
    if consoleauth is not None:
        values["conf"] = {"nova": {"consoleauth": consoleauth}}
    path = os.path.join(tmp, "values.yaml")
    with open(path, "w") as f:
        yaml.safe_dump(values, f)
    r = subprocess.run(["helm", "template", "nova-gate", chart, "--namespace", "openstack", "--kube-version", "1.36.0",
                        "-f", path], capture_output=True, text=True)
    if r.returncode != 0:
        print("FAILED MEASUREMENT: nova (%s) does not render: %s" % (kind, r.stderr.strip()))
        sys.exit(2)
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def data(docs, kind, name, key):
    for d in docs:
        if d.get("kind") == kind and d["metadata"]["name"] == name:
            value = (d.get("data") or {}).get(key)
            if value is None:
                return None
            return base64.b64decode(value).decode() if kind == "Secret" else value
    return None


def check(docs, kind):
    """[problem] of the nova.conf the console proxy of this kind reads; empty when the session limit is on."""
    proxy = "nova-" + KINDS[kind]
    deployments = [d for d in docs if d.get("kind") == "Deployment" and d["metadata"]["name"] == proxy]
    if len(deployments) != 1:
        return ["%s: %d Deployments named %s" % (kind, len(deployments), proxy)]
    pod = deployments[0]["spec"]["template"]["spec"]
    volumes = {v["name"]: v for v in pod.get("volumes") or []}
    secrets = []
    for c in pod["containers"]:
        for m in c.get("volumeMounts") or []:
            if m["mountPath"] == "/etc/nova/nova.conf":
                secrets.append((volumes[m["name"]].get("secret") or {}).get("secretName"))
    if len(secrets) != 1 or not secrets[0]:
        return ["%s: %s mounts /etc/nova/nova.conf from no Secret" % (kind, proxy)]
    scripts = [d["data"]["nova-console-proxy.sh"] for d in docs
               if d.get("kind") == "ConfigMap" and "nova-console-proxy.sh" in (d.get("data") or {})]
    if len(scripts) != 1 or "--config-file /etc/nova/nova.conf" not in scripts[0]:
        return ["%s: the proxy script does not read /etc/nova/nova.conf" % kind]
    conf = data(docs, "Secret", secrets[0], "nova.conf")
    if not conf:
        return ["%s: Secret %s holds no nova.conf" % (kind, secrets[0])]
    ini = configparser.ConfigParser(strict=False, interpolation=None, default_section="\0")
    ini.read_string(conf)
    got = ini.get("consoleauth", "enforce_session_timeout", fallback=None)
    if got != "true":
        return ["%s: %s reads [consoleauth] enforce_session_timeout = %s, want true" % (kind, proxy, got)]
    return []


failures = []
with tempfile.TemporaryDirectory() as tmp:
    chart = stage(tmp)
    for kind in KINDS:
        failures += check(render(chart, tmp, kind), kind)
        off = check(render(chart, tmp, kind, {"enforce_session_timeout": False}), kind)
        if not (len(off) == 1 and "= false" in off[0]):
            failures.append("%s: the override false did not reach nova.conf, or was not refused: %s" % (kind, off))
        # a null removes the chart's own section: the planted "line is missing" case
        gone = check(render(chart, tmp, kind, {"enforce_session_timeout": None}), kind)
        if not (len(gone) == 1 and "= None" in gone[0]):
            failures.append("%s: a nova.conf without the line was not refused: %s" % (kind, gone))

for f in failures:
    print("FAIL: " + f)
if failures:
    sys.exit(1)
print("ok: %d console kinds close a session when its time ends by default; off and missing are refused" % len(KINDS))
