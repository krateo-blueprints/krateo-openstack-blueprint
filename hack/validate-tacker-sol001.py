#!/usr/bin/env python3
"""Both Tacker daemons put the SOL001 common types where Tacker reads them.

Tacker (stable/2026.2, tacker/tosca/utils.py) reads <proj_root>/etc/etsi-nfv/sol001/2.6.1/etsi_nfv_sol001_common_types.yaml,
where proj_root (tacker/common/utils.py) is the directory that holds the tacker package. Its installed package does not
contain that file (bug 2065462), so the chart places it at start (templates/_sol001.tpl).

Renders blueprints/tacker/chart and, for tacker-server and tacker-conductor, runs the marked block of the script the
container starts, against a stand-in site-packages holding Tacker's own proj_root(). The file the block copies is the
one the container's volumeMounts put there, taken from the rendered ConfigMap. Fails unless the file then lies at the
path above with the upstream content, and the block comes before the daemon is started. Also fails when the images
leave the series this path was read from: read tosca_tmpl_local_defs() again then.

usage: validate-tacker-sol001.py [--self-test] <repo>
"""
import copy
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("job_hooks", HERE / "validate-job-hooks.py")
job_hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job_hooks)

SERIES = "2026.2-"
NAME = "etsi_nfv_sol001_common_types.yaml"
READ_AT = os.path.join("etc", "etsi-nfv", "sol001", "2.6.1", NAME)
# sha256 of etc/etsi-nfv/sol001/2.6.1/<NAME> in openstack/tacker stable/2026.2
UPSTREAM = "18a277cc398e1ee6785766014a7a668e3b11d2b78b580b4ca3417ba6a63633d8"
PROJ_ROOT = '''import os


def proj_root():
    dir_to_common = os.path.dirname(os.path.abspath(__file__))
    return "/".join(dir_to_common.split('/')[:-2])
'''
DAEMONS = (("Deployment", "tacker-server"), ("StatefulSet", "tacker-conductor"))


def without_header(text):
    """The file without the comment lines this chart put above the upstream content."""
    lines = text.splitlines(True)
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    return "".join(lines)


def mounted(container, pod, configmaps, path):
    """The text the container sees at path, or None if no ConfigMap mount puts a file there."""
    for m in container.get("volumeMounts") or []:
        if m.get("mountPath") != path:
            continue
        for v in pod.get("volumes") or []:
            if v["name"] == m["name"] and "configMap" in v:
                return configmaps.get(v["configMap"]["name"], {}).get(m.get("subPath"))
    return None


def check_daemon(kind, name, docs):
    configmaps = {d["metadata"]["name"]: d.get("data") or {} for d in docs if d.get("kind") == "ConfigMap"}
    found = [d for d in docs if d.get("kind") == kind and d["metadata"]["name"] == name]
    if not found:
        return ["%s/%s is not rendered" % (kind, name)]
    pod = found[0]["spec"]["template"]["spec"]
    c = [x for x in pod["containers"] if x["name"] == name][0]
    if not c["image"].rsplit(":", 1)[-1].startswith(SERIES):
        return ["%s runs %s, not the %sseries the path was read from" % (name, c["image"], SERIES)]
    script = mounted(c, pod, configmaps, (c.get("command") or [""])[-1])
    if script is None:
        return ["%s: its start script is not mounted" % name]
    m = re.search(r"^# sol001: begin\n(.*?)^# sol001: end\n", script, re.M | re.S)
    if not m:
        return ["%s: its start script places no SOL001 file" % name]
    if re.search(r"^%s( |$|\\)" % name, script[:m.start()], re.M) or \
            not re.search(r"^%s( |$|\\)" % name, script[m.end():], re.M):
        return ["%s: the SOL001 file is not placed before the daemon starts" % name]
    block = m.group(1)
    with tempfile.TemporaryDirectory() as tmp:
        site, root = Path(tmp) / "site-packages", Path(tmp) / "root"
        (site / "tacker" / "common").mkdir(parents=True)
        (site / "tacker" / "__init__.py").write_text("")
        (site / "tacker" / "common" / "__init__.py").write_text("")
        (site / "tacker" / "common" / "utils.py").write_text(PROJ_ROOT)
        # every /tmp path the block names is taken from the container's mounts
        for i, path in enumerate(sorted(set(re.findall(r"/tmp/[A-Za-z0-9_.-]+", block)))):
            text = mounted(c, pod, configmaps, path)
            local = root / ("%d" % i)
            local.parent.mkdir(exist_ok=True)
            if text is not None:
                local.write_text(text)
            block = block.replace(path, str(local))
        r = subprocess.run(["bash", "-c", block], env=dict(os.environ, PYTHONPATH=str(site), PYTHONDONTWRITEBYTECODE="1"),
                           cwd=tmp, capture_output=True, text=True)
        target = site / READ_AT
        if r.returncode != 0 or not target.is_file():
            return ["%s: nothing at <site-packages>/%s (exit %d: %s)" % (name, READ_AT, r.returncode, r.stderr.strip()[-300:])]
        if hashlib.sha256(without_header(target.read_text()).encode()).hexdigest() != UPSTREAM:
            return ["%s: the file at %s is not Tacker's" % (name, READ_AT)]
    return []


def check(docs):
    return [p for kind, name in DAEMONS for p in check_daemon(kind, name, docs)]


def self_test(docs):
    """Each planted fault must turn the check red."""
    def scripts(docs, old, new):
        for d in docs:
            if d.get("kind") == "ConfigMap":
                for k in d.get("data") or {}:
                    if k.endswith(".sh"):
                        d["data"][k] = d["data"][k].replace(old, new)

    def no_mount(docs):
        for d in docs:
            if d.get("kind") == "Deployment":
                for c in d["spec"]["template"]["spec"]["containers"]:
                    c["volumeMounts"] = [m for m in c["volumeMounts"] if not m["mountPath"].endswith(NAME)]

    def other_series(docs):
        for d in docs:
            if d.get("kind") == "StatefulSet":
                d["spec"]["template"]["spec"]["containers"][0]["image"] = "x/tacker:2027.1-1"

    faults = {
        "another directory": lambda d: scripts(d, "sol001/2.6.1", "sol001/2.6.2"),
        "no mount": no_mount,
        "no block": lambda d: scripts(d, "# sol001: begin", "# begin"),
        "another series": other_series,
    }
    wrong = []
    for label, plant in faults.items():
        broken = copy.deepcopy(docs)
        plant(broken)
        if not check(broken):
            wrong.append(label)
    print("self-test: %d planted fault(s), %d not seen %s" % (len(faults), len(wrong), ", ".join(wrong)))
    return 1 if wrong else 0


def main():
    args = [a for a in sys.argv[1:] if a != "--self-test"]
    root = Path(args[0] if args else ".")
    with tempfile.TemporaryDirectory() as work:
        docs = job_hooks.render(root / "blueprints/tacker/chart", root / "charts/helm-toolkit", "tacker", Path(work), [])
    if "--self-test" in sys.argv:
        if check(docs):
            print("self-test: the unchanged render already fails: %s" % check(docs))
            return 1
        return self_test(docs)
    problems = check(docs)
    for p in problems:
        print("FAIL: %s" % p)
    if not problems:
        print("ok: both Tacker daemons put %s where Tacker reads it" % NAME)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
