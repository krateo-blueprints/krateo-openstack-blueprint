#!/usr/bin/env python3
"""Blazar's free pool is made by the chart's bootstrap, and nothing switches on a Nova filter the image does not have.

    hack/validate-blazar-freepool.py [--self-test] [repo-root]

Blazar adds a compute host to the Nova aggregate `freepool` and never creates that aggregate. Measured on 2026.2: the
first add answers 404, but has already made the Placement provider blazar_<host>, so every later add answers 409 even once
somebody has made the aggregate.

  1. At its defaults the blazar chart renders a bootstrap Job that waits for nova-api, with its script in blazar-bin.
  2. The script, run against a stand-in `openstack`: no pool: one create; a pool: no create; a lookup that fails while the
     pool is there: the script fails and no second pool appears.
  3. The name created is the one blazar.conf gives ([nova] aggregate_freepool_name, the section Blazar reads), also when
     it is changed, and a name with shell characters stays a name. Further commands run afterwards, as written.
  4. In the umbrella, blazar depends on nova.
  5. No default names blazar-nova's BlazarFilter while nova-scheduler runs an image without that package: Nova then does
     not start its scheduler.

--self-test plants one fault for each rule and fails unless that fault is reported.
"""
import base64
import configparser
import copy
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

ARGS = [a for a in sys.argv[1:] if a != "--self-test"]
ROOT = os.path.abspath(ARGS[0] if ARGS else ".")
if shutil.which("helm") is None:
    print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
    sys.exit(2)

OPENSTACK_STUB = r"""#!/bin/bash
printf '%s\n' "$*" >> "$GATE_LOG"
if [ "$1 $2" = "aggregate show" ]; then
  [ -n "${GATE_SHOW_FAILS:-}" ] && exit 1
  grep -Fxq -- "$3" "$GATE_POOLS"
  exit $?
fi
if [ "$1 $2" = "aggregate create" ]; then
  grep -Fxq -- "$3" "$GATE_POOLS" && exit 1
  printf '%s\n' "$3" >> "$GATE_POOLS"
fi
exit 0
"""


def render(tmp, values):
    work = tempfile.mkdtemp(dir=tmp)
    chart = os.path.join(work, "blazar")
    shutil.copytree(os.path.join(ROOT, "blueprints", "blazar", "chart"), chart)
    cy = os.path.join(chart, "Chart.yaml")
    text = open(cy).read().replace("CHART_VERSION", "0.0.0-gate")
    open(cy, "w").write(text)
    shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(chart, "charts", "helm-toolkit"))
    vf = os.path.join(work, "values.yaml")
    with open(vf, "w") as f:
        yaml.safe_dump(values, f)
    r = subprocess.run(["helm", "template", "blazar-gate", chart, "--namespace", "openstack", "--kube-version", "1.36.0",
                        "-f", vf], capture_output=True, text=True)
    if r.returncode != 0:
        print("FAILED MEASUREMENT: the blazar chart does not render: " + r.stderr.strip()[-300:])
        sys.exit(2)
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def read(docs):
    """(bootstrap.sh or None, the services the bootstrap Job waits for, blazar.conf's free pool name or None)"""
    script, waits, pool = None, "", None
    for d in docs:
        kind, name = d.get("kind"), d.get("metadata", {}).get("name")
        if kind == "ConfigMap" and name == "blazar-bin":
            script = d["data"].get("bootstrap.sh")
        if kind == "Job" and name == "blazar-bootstrap":
            for c in d["spec"]["template"]["spec"].get("initContainers") or []:
                for e in c.get("env") or []:
                    if e["name"] == "DEPENDENCY_SERVICE":
                        waits = e.get("value") or ""
        if kind == "Secret" and name == "blazar-etc":
            cp = configparser.ConfigParser(interpolation=None, strict=False, default_section="\0")
            cp.read_string(base64.b64decode(d["data"]["blazar.conf"]).decode())
            pool = cp.get("nova", "aggregate_freepool_name", fallback=None)
    return script, waits, pool


def run(tmp, script, pools, show_fails=False):
    work = tempfile.mkdtemp(dir=tmp)
    os.mkdir(os.path.join(work, "bin"))
    stub = os.path.join(work, "bin", "openstack")
    open(stub, "w").write(OPENSTACK_STUB)
    os.chmod(stub, 0o755)
    state, log = os.path.join(work, "pools"), os.path.join(work, "log")
    open(state, "w").write("".join(p + "\n" for p in pools))
    open(log, "w").close()
    sp = os.path.join(work, "bootstrap.sh")
    open(sp, "w").write(script)
    env = {"PATH": os.path.join(work, "bin") + os.pathsep + os.environ.get("PATH", ""), "GATE_POOLS": state,
           "GATE_LOG": log}
    if show_fails:
        env["GATE_SHOW_FAILS"] = "1"
    r = subprocess.run(["bash", sp], env=env, capture_output=True, text=True, cwd=work)
    return r.returncode, open(state).read().splitlines(), open(log).read().splitlines(), work


def names(node):
    if isinstance(node, dict):
        return any(names(v) for v in node.values())
    if isinstance(node, list):
        return any(names(v) for v in node)
    return isinstance(node, str) and ("BlazarFilter" in node or "blazarnova" in node)


def check(tmp, m):
    out = []
    script, waits, pool = read(m["default"])
    if script is None:
        out.append("1: no bootstrap.sh in blazar-bin at the chart's defaults")
    if "nova-api" not in waits:
        out.append("1: the bootstrap Job does not wait for nova-api (waits: %r)" % waits)
    if pool is None:
        out.append("3: blazar.conf has no [nova] aggregate_freepool_name")
    if script is not None:
        rc, pools, calls, _ = run(tmp, script, [])
        creates = [c for c in calls if c.startswith("aggregate create")]
        if rc != 0 or pools != [pool] or len(creates) != 1:
            out.append("2: with no pool: rc %d, pools %r, creates %r" % (rc, pools, creates))
        rc, pools, calls, _ = run(tmp, script, [pool or "freepool"])
        if rc != 0 or any(c.startswith("aggregate create") for c in calls):
            out.append("2: with the pool there: rc %d, calls %r" % (rc, calls))
        rc, pools, calls, _ = run(tmp, script, [pool or "freepool"], show_fails=True)
        if rc == 0 or len(pools) != 1:
            out.append("2: with a failing lookup: rc %d (must fail), pools %r (must stay one)" % (rc, pools))
    for label in ("renamed", "hostile"):
        want = m[label + "_name"]
        s, _, p = read(m[label])
        if s is None:
            out.append("3: %s: no bootstrap.sh" % label)
            continue
        rc, pools, calls, work = run(tmp, s, [])
        if rc != 0 or pools != [want] or p != want or os.path.exists(os.path.join(work, "planted")):
            out.append("3: %s name: rc %d, created %r, blazar.conf %r, want %r" % (label, rc, pools, p, want))
        if label == "renamed" and "token issue --note {{ .Release.Name }}" not in calls:
            out.append("3: the further commands did not run as written (calls %r)" % calls)
    blazar = [c for c in m["umbrella"].get("components") or [] if c.get("name") == "blazar"]
    if not blazar or "nova" not in (blazar[0].get("deps") or []):
        out.append("4: the umbrella's blazar component does not depend on nova")
    image = m["nova"]["images"]["tags"]["nova_scheduler"]
    if image.startswith("quay.io/airshipit/nova:") and (names(m["nova"]) or names(m["umbrella"])):
        out.append("5: a default names BlazarFilter while nova-scheduler runs %s, which has no blazar-nova" % image)
    return out


def main():
    with tempfile.TemporaryDirectory() as tmp:
        hostile = "a'; touch planted; '$(touch planted)"
        m = {
            "default": render(tmp, {}),
            "renamed_name": "reserved-hosts",
            "renamed": render(tmp, {"conf": {"blazar": {"nova": {"aggregate_freepool_name": "reserved-hosts"}}},
                                    "bootstrap": {"script": "openstack token issue --note '{{ .Release.Name }}'"}}),
            "hostile_name": hostile,
            "hostile": render(tmp, {"conf": {"blazar": {"nova": {"aggregate_freepool_name": hostile}}}}),
            "umbrella": yaml.safe_load(open(os.path.join(ROOT, "blueprints/openstack/chart/values.yaml"))),
            "nova": yaml.safe_load(open(os.path.join(ROOT, "blueprints/nova/chart/values.yaml"))),
        }
        found = check(tmp, m)
        if "--self-test" not in sys.argv:
            for f in found:
                print("FAIL: " + f)
            if found:
                sys.exit(1)
            print("OK: the bootstrap makes Blazar's free pool once, waits for Nova, and no default names BlazarFilter")
            return
        if found:
            print("FAILED MEASUREMENT: the tree already fails, so no planted fault can be judged: %r" % found)
            sys.exit(2)

        def script_edit(old, new):
            def f(mm):
                for d in mm["default"]:
                    if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "blazar-bin":
                        assert old in d["data"]["bootstrap.sh"], "the planted fault no longer applies: %r" % old
                        d["data"]["bootstrap.sh"] = d["data"]["bootstrap.sh"].replace(old, new)
            return f

        def no_script(mm):
            for d in mm["default"]:
                if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "blazar-bin":
                    del d["data"]["bootstrap.sh"]

        def no_wait(mm):
            for d in mm["default"]:
                if d.get("kind") == "Job" and d["metadata"]["name"] == "blazar-bootstrap":
                    for c in d["spec"]["template"]["spec"]["initContainers"]:
                        for e in c.get("env") or []:
                            if e["name"] == "DEPENDENCY_SERVICE":
                                e["value"] = e["value"].replace("openstack:nova-api", "")

        def unquoted(mm):
            for d in mm["hostile"]:
                if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "blazar-bin":
                    lines = d["data"]["bootstrap.sh"].split("\n")
                    d["data"]["bootstrap.sh"] = "\n".join(
                        "pool='%s'" % mm["hostile_name"] if l.startswith("pool=") else l for l in lines)

        def no_dep(mm):
            for c in mm["umbrella"]["components"]:
                if c["name"] == "blazar":
                    c["deps"] = [d for d in c["deps"] if d != "nova"]

        def filter_on(mm):
            mm["nova"].setdefault("conf", {}).setdefault("nova", {})["filter_scheduler"] = {
                "enabled_filters": "ComputeFilter,BlazarFilter"}

        faults = [
            ("no script", "1:", no_script),
            ("no wait for Nova", "1:", no_wait),
            ("no create", "2:", script_edit("openstack aggregate create", ": openstack aggregate create")),
            ("create every time", "2:", script_edit(">/dev/null 2>&1 || openstack", ">/dev/null 2>&1 ; openstack")),
            ("a failed create ignored", "2:", script_edit('create "${pool}" >/dev/null', 'create "${pool}" || true')),
            ("another name", "2:", script_edit("pool='freepool'", "pool='freepool2'")),
            ("name not quoted", "3:", unquoted),
            ("nova not a dependency", "4:", no_dep),
            ("BlazarFilter on by default", "5:", filter_on),
        ]
        bad = 0
        for label, rule, plant in faults:
            mm = copy.deepcopy(m)
            plant(mm)
            got = [f for f in check(tmp, mm) if f.startswith(rule)]
            print("%s: planted %s: %s" % ("OK" if got else "FAIL", label, got[0] if got else "NOT REPORTED"))
            bad += 0 if got else 1
        sys.exit(1 if bad else 0)


main()
