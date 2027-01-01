#!/usr/bin/env python3
"""Processes that Python starts are started with fork, and the services come with the service they read.

    hack/validate-cotyledon-fork.py [repo root] [--self-test]

  1. Every program that a long-running container of an OpenStack image starts, on or off by default, is in
     hack/process-start.yaml, and the image is of the series the sources were read at. So neither a new program nor a new
     release is missed.
  2. A program under needs_fork_file: PYTHONPATH names a directory with a sitecustomize.py from a ConfigMap of the chart, and
     Python, started with that file, has chosen fork. Python's default since 3.14 is forkserver. With it an ended cotyledon worker is
     never started again, and a child has neither the configuration nor the logging of its program. In the 2026.2 test
     cloudkitty's processor lost its worker when gnocchi refused a connection, and nothing was rated from then on.
     No other program has the file.
  3. A program under python_3_12 runs from an image on Ubuntu 24.04. With any other image this fails: give it the file then.
  4. octavia-health-manager has its liveness probe, run here against made-up process lists (Linux only): one of its processes
     or a pool worker missing is not alive, and another container's processes do not count.
  5. cloudkitty's processor waits for the gnocchi-api Service when its collector or its fetcher is gnocchi, and only then.
  6. In the umbrella cloudkitty depends on gnocchi, and masakari and watcher on nova.

--self-test plants a fault for each rule in the rendered objects and expects it to be found.
Fails when PyYAML or helm is missing, when a chart does not render, and when a listed program of needs_fork_file or python_3_12 is
found nowhere (no input is not a pass).
"""
import copy
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("job_hooks", HERE / "validate-job-hooks.py")
job_hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job_hooks)

RECORD = "hack/process-start.yaml"
CLASSES = ("needs_fork_file", "chooses_fork", "no_processes", "python_3_12")
SERIES = re.compile(r":(20\d\d\.\d)\b")          # only OpenStack images carry a release in their tag
NOBLE = re.compile(r"ubuntu[-_]noble")
SHELLS = ("bash", "sh", "dumb-init", "tini", "env")
STARTS = re.compile(r"^\s*exec\s+(?:[A-Z_]+=\S+\s+)*([\w./-]+)", re.M)
VARIANTS = {"nova": [["--set", "console.console_kind=spice", "--set", "manifests.deployment_spiceproxy=true"],
                     ["--set", "console.console_kind=serial", "--set", "manifests.deployment_serialproxy=true"]],
            "neutron": [["--set", "network.backend={openvswitch,sriov}", "--set", "manifests.daemonset_sriov_agent=true"],
                        ["--set", "network.backend={ovn}", "--set", "manifests.daemonset_ovn_agent=true", "--set",
                         "manifests.daemonset_ovn_metadata_agent=true", "--set", "manifests.daemonset_ovn_vpn_agent=true"]]}
OTHER_COLLECTOR = ["--set", "conf.cloudkitty.collect.collector=prometheus", "--set", "conf.cloudkitty.fetcher.backend=prometheus"]
NEEDS = {"cloudkitty": "gnocchi", "masakari": "nova", "watcher": "nova"}
LIVE = "octavia-health-manager-live.py"


def configmaps(docs):
    return {d["metadata"]["name"]: d.get("data") or {} for d in docs if d.get("kind") == "ConfigMap"}


def mounted(pod, cont, maps):
    """{path in the container: text} of every file mounted from a ConfigMap with a subPath."""
    vols = {v["name"]: (v.get("configMap") or {}).get("name") for v in pod.get("volumes") or []}
    return {m["mountPath"]: maps.get(vols.get(m["name"]), {}).get(m["subPath"])
            for m in cont.get("volumeMounts") or [] if m.get("subPath") and vols.get(m["name"])}


def started(cont, files, known):
    """The programs a container starts, None when the script it names is not in this render. Its command, or every `exec` of the mounted
    script (or `-c` text); a script without an `exec` starts what stands first on a line and is listed, or is named like a listed
    program (swift-..., neutron-...), so that a new one is not missed. cgexec is looked through: libvirt's script uses it."""
    command = [str(c) for c in (cont.get("command") or []) + (cont.get("args") or [])]
    if not command:
        return set()
    shell = os.path.basename(command[0]) in SHELLS
    inline = command[command.index("-c") + 1] if "-c" in command[1:3] else ""
    scripts = [w for w in command[:3] + inline.split()[:1] if w in files]
    if any(not files[w] for w in scripts):
        return None
    texts = [files[w] for w in scripts] + [inline]
    found = {os.path.basename(p) for t in texts for p in STARTS.findall(t)}
    if not found:
        names = "|".join(map(re.escape, sorted(known, key=len, reverse=True)))
        families = "|".join(sorted({p.split("-")[0] for p in known if "-" in p}))
        line = re.compile(r"^\s*(?:cgexec\s.*\s)?((?:%s)-[a-z0-9-]+|%s)(?=\s|$)" % (families, names), re.M)
        found = {p for t in texts for p in line.findall(t)}
    if not found:
        found = {os.path.basename(w) for w in scripts if os.path.basename(w) in known}
    if command[0] not in files and not shell:
        found.add(os.path.basename(command[0]))
    return found


def chosen(text):
    """The start method Python has chosen after reading this sitecustomize.py; "None" when it chose nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "sitecustomize.py").write_text(text)
        r = subprocess.run([sys.executable, "-c", "import multiprocessing as m; print(m.get_start_method(allow_none=True))"],
                           capture_output=True, text=True, cwd=tmp, env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": tmp})
    return (r.stdout.strip() or "nothing") if r.returncode == 0 else "error: " + r.stderr.strip()[-120:]


def programs_of(record):
    """{program: class}"""
    out = {}
    for c in CLASSES:
        for entry in record.get(c) or []:
            for p in entry["programs"]:
                if p in out:
                    raise RuntimeError("%s lists %s twice" % (RECORD, p))
                out[p] = c
    if not out:
        raise RuntimeError("%s lists no program" % RECORD)
    return out


def workers(docs, record):
    """(faults, programs found) of rules 1 to 3; docs is a list of renders, each with its own ConfigMaps."""
    bad, found, known = set(), set(), programs_of(record)
    unread, read_ = set(), set()
    for render in docs:
        maps = configmaps(render)
        for d in render:
            if d.get("kind") not in ("Deployment", "StatefulSet", "DaemonSet"):
                continue
            pod = d["spec"]["template"]["spec"]
            for cont in pod.get("containers") or []:
                where, files = "%s/%s, container %s," % (d["kind"], d["metadata"]["name"], cont["name"]), mounted(pod, cont, maps)
                series = SERIES.search(cont.get("image", ""))
                own = gate_tag(cont.get("image", ""))
                if not series and not own:
                    continue
                if series and series.group(1) != str(record.get("series")):
                    bad.add("%s runs %s, and %s was read at %s: read the sources again" % (where, cont["image"], RECORD, record.get("series")))
                programs = started(cont, files, known)
                if programs is None:                     # a script its chart writes with another backend only
                    unread.add(where)
                    continue
                read_.add(where)
                if not programs:
                    bad.add("%s: cannot tell which program it starts (no command, and no exec in its script)" % where)
                path = [e.get("value") for e in cont.get("env") or [] if e.get("name") == "PYTHONPATH"]
                text = files.get("%s/sitecustomize.py" % path[0]) if path else None
                for program in programs:
                    found.add(program)
                    kind = known.get(program)
                    if kind is None:
                        bad.add("%s starts %s, which is not in %s: read how it starts its processes" % (where, program, RECORD))
                    elif kind == "python_3_12" and not NOBLE.search(cont["image"]):
                        bad.add("%s starts %s from %s, which is not on Python 3.12: it needs the python_fork file" % (where, program, cont["image"]))
                    elif kind == "needs_fork_file" and not text:
                        bad.add("%s starts %s without a sitecustomize.py on PYTHONPATH: its processes get no configuration and are not watched" % (where, program))
                    elif kind == "needs_fork_file" and chosen(text) != "fork":
                        bad.add("%s starts %s and its sitecustomize.py chooses %s, not fork" % (where, program, chosen(text)))
                if text and not any(known.get(p) == "needs_fork_file" for p in programs):
                    bad.add("%s has the python_fork file, and %s does not list its program under needs_fork_file" % (where, RECORD))
    bad |= {"%s: its script is in no render, so its program is unknown" % w for w in unread - read_}
    return sorted(bad), found


def gate_tag(image):
    return job_hooks.gate_values.OWN_TAG in image


def missing(found, record):
    return ["%s is listed in %s and no container starts it" % (p, RECORD) for p, c in sorted(programs_of(record).items())
            if c in ("needs_fork_file", "python_3_12") and p not in found]


# (parent, age, command, in this container) of made-up processes, and whether the probe passes. Every case runs after "full".
MAIN, KID = (1, 100, True), (10, 101, True)
POOL = {20 + i: (11, 110, True) for i in range(4)}
LIVE_CASES = [
    ("full", {10: MAIN, 11: KID, 12: KID, **POOL}, True),
    ("no heartbeat yet, after a new start", {30: (1, 200, True), 31: (30, 201, True), 32: (30, 201, True)}, True),
    ("the listener has ended, its pool is an orphan", {10: MAIN, 12: KID, **{p: (1, 110, True) for p in POOL}}, False),
    ("the health check has ended", {10: MAIN, 11: KID, **POOL}, False),
    ("a pool has lost its workers", {10: MAIN, 11: KID, 12: KID, 20: POOL[20], 21: POOL[21]}, False),
    ("both pools have lost their workers", {10: MAIN, 11: KID, 12: KID}, False),
    ("only another container's health manager is whole", {10: (1, 100, False), 11: (10, 101, False), 12: (10, 101, False)}, False),
]


def liveness(docs):
    """Rule 4."""
    for render in docs:
        for d in render:
            if d.get("kind") != "DaemonSet" or not d["metadata"]["name"].startswith("octavia-health-manager"):
                continue
            pod = d["spec"]["template"]["spec"]
            cont = pod["containers"][0]
            command = ((cont.get("livenessProbe") or {}).get("exec") or {}).get("command") or [""]
            text = mounted(pod, cont, configmaps(render)).get(command[-1])
            if not text or not command[-1].endswith(LIVE):
                return ["octavia-health-manager has no liveness probe with %s: nobody notices that its listener has ended" % LIVE]
            return live_cases(text)
    return ["no DaemonSet octavia-health-manager was rendered"]


def live_cases(text):
    bad = []
    with tempfile.TemporaryDirectory() as tmp:
        for name, procs, alive in LIVE_CASES:
            state = Path(tmp, "state")
            for step in (LIVE_CASES[0][1], procs):
                code = run_live(text, step, state)
            if (code == 0) != alive:
                bad.append("%s, %s: exit %s, want %s" % (LIVE, name, code, "0" if alive else "1"))
            if state.exists():
                state.unlink()
    return bad


def run_live(text, procs, state):
    """The probe's own code, its processes() fed from a made-up /proc."""
    fake = {"__name__": "live"}
    os.environ["HEALTH_MANAGER_LIVE_STATE"] = str(state)
    exec(compile(text, LIVE, "exec"), fake)
    with tempfile.TemporaryDirectory() as root:
        for pid, (parent, age, here) in {**{p: v for p, v in procs.items()}, "self": (0, 0, True)}.items():
            d = Path(root, str(pid))
            Path(d, "ns").mkdir(parents=True)
            os.symlink("mnt:[1]" if here else "mnt:[2]", str(d / "ns" / "mnt"))
            (d / "cmdline").write_bytes(b"/v/bin/python3\0/v/bin/octavia-health-manager\0--config-file\0x\0")
            (d / "stat").write_text("%s (octavia-health-) S %d %s %d 0" % (pid, parent, " ".join(["0"] * 17), age))
        real_open, real_os = open, os

        def under(path):
            return root + path[5:] if str(path).startswith("/proc") else path

        class FakeOs:
            path, getenv = real_os.path, staticmethod(real_os.getenv)
            readlink = staticmethod(lambda p: real_os.readlink(under(p)))
            listdir = staticmethod(lambda p: real_os.listdir(under(p)))
        fake["os"], fake["open"] = FakeOs, lambda p, *a, **kw: real_open(under(p), *a, **kw)
        stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
        try:
            fake["main"]()
            return 0
        except SystemExit as e:
            return e.code
        finally:
            sys.stderr.close()
            sys.stderr = stderr


def waits_for_gnocchi(docs):
    pods = [d["spec"]["template"]["spec"] for d in docs if d.get("kind") == "StatefulSet" and d["metadata"]["name"] == "cloudkitty-processor"]
    return bool(pods) and "gnocchi-api" in job_hooks.deps_of(pods[0])[1]


def waiting(default, other):
    bad = [] if waits_for_gnocchi(default) else ["cloudkitty's processor does not wait for gnocchi-api, which it asks as soon as it starts"]
    return bad + (["cloudkitty's processor waits for gnocchi-api with another collector and fetcher"] if waits_for_gnocchi(other) else [])


def umbrella(components):
    deps = {c["name"]: c.get("deps") or [] for c in components}
    return ["the umbrella's %s does not depend on %s" % (c, need) for c, need in NEEDS.items() if need not in deps.get(c, [])]


def read(root):
    """({chart: its renders}, cloudkitty with other sources, the umbrella's components, the record)"""
    gv, docs = job_hooks.gate_values, {}
    toolkit = root / "charts" / "helm-toolkit"
    with tempfile.TemporaryDirectory() as tmp:
        for chart in sorted((root / "blueprints").glob("*/chart")):
            name = chart.parent.name
            if name in ("openstack", "openstack-monitoring") or not (chart / "values.yaml").is_file():
                continue

            def render(extra):
                return job_hooks.render(chart, toolkit, name, Path(tmp), extra)
            man = (yaml.safe_load((chart / "values.yaml").read_text()) or {}).get("manifests") or {}
            off = [k for k, v in sorted(man.items()) if v is False and (k.startswith(("daemonset_", "deployment_", "statefulset_")) or k.endswith("_monitor"))]
            docs[name] = [render([])] + [render(v) for v in VARIANTS.get(name, [])]
            if off:
                try:
                    docs[name].append(render(gv.switch_args(off)))
                except RuntimeError:                     # some exclude each other: one at a time
                    for k in off:
                        try:
                            docs[name].append(render(gv.switch_args([k])))
                        except RuntimeError as e:
                            print("note  %s with manifests.%s does not render: %s" % (name, k, str(e).splitlines()[-1][:160]))
        other = job_hooks.render(root / "blueprints/cloudkitty/chart", toolkit, "cloudkitty", Path(tmp), OTHER_COLLECTOR)
    record = yaml.safe_load((root / RECORD).read_text())
    return docs, other, yaml.safe_load((root / "blueprints/openstack/chart/values.yaml").read_text())["components"], record


def problems(docs, other, components, record):
    bad, found = workers([r for c in docs.values() for r in c], record)
    return bad + missing(found, record) + liveness(docs["octavia"]) + waiting(docs["cloudkitty"][0], other) + umbrella(components)


def self_test(*inputs):
    def containers(d, name):
        return [c for chart in d.values() for r in chart for o in r if o.get("kind") in ("Deployment", "StatefulSet", "DaemonSet")
                and o["metadata"]["name"].startswith(name) for c in o["spec"]["template"]["spec"]["containers"]]

    def text(d, chart, key, old, new):
        for r in d[chart]:
            for o in r:
                if o.get("kind") == "ConfigMap" and key in (o.get("data") or {}):
                    assert old in o["data"][key], "the self-test's text %r is not in %s" % (old, key)
                    o["data"][key] = o["data"][key].replace(old, new)

    def no_env(d, *_):
        for c in containers(d, "aodh-evaluator"):
            c.pop("env")

    def no_mount(d, *_):
        for c in containers(d, "ceilometer-compute"):
            c["volumeMounts"] = [m for m in c["volumeMounts"] if m.get("subPath") != "sitecustomize.py"]

    def other_method(d, *_):
        text(d, "cloudkitty", "sitecustomize.py", '("fork")', '("spawn")')

    def newer_image(d, *_):
        for c in containers(d, "gnocchi-metricd"):
            c["image"] = c["image"].replace("noble", "resolute")

    def next_series(d, *_):
        for c in containers(d, "nova-scheduler"):
            c["image"] = c["image"].replace("2026.2", "2027.1")

    def new_program(_d, _o, _c, record):
        for e in record["chooses_fork"]:
            e["programs"] = [p for p in e["programs"] if p != "heat-engine"]

    def not_there(d, *_):
        for chart in d["aodh"]:
            chart[:] = [o for o in chart if o["metadata"]["name"] != "aodh-notifier"]

    def not_asked(d, *_):
        sample = copy.deepcopy(next(c for c in containers(d, "aodh-evaluator")))
        for c in containers(d, "cinder-scheduler"):
            c["env"] = (c.get("env") or []) + sample["env"]
        for r in d["cinder"]:
            for o in r:
                if o.get("kind") in ("Deployment", "StatefulSet") and o["metadata"]["name"] == "cinder-scheduler":
                    o["spec"]["template"]["spec"]["volumes"].append({"name": "zz", "configMap": {"name": "zz"}})
                    o["spec"]["template"]["spec"]["containers"][0]["volumeMounts"].append(
                        {"name": "zz", "mountPath": "/opt/python-fork/sitecustomize.py", "subPath": "sitecustomize.py"})
            r.append({"kind": "ConfigMap", "metadata": {"name": "zz"}, "data": {"sitecustomize.py": "x = 1\n"}})

    def no_liveness(d, *_):
        for c in containers(d, "octavia-health-manager"):
            c.pop("livenessProbe")

    def blind_to_children(d, *_):
        text(d, "octavia", LIVE, "CHILDREN = 2", "CHILDREN = 1")

    def blind_to_pool(d, *_):
        text(d, "octavia", LIVE, "if pool < seen:", "if False:")

    def no_wait(d, o, *_):
        d["cloudkitty"][0][:] = [x for x in d["cloudkitty"][0] if x.get("kind") != "StatefulSet"] + [x for x in o if x.get("kind") == "StatefulSet"]

    def always_waits(d, o, *_):
        o[:] = copy.deepcopy(d["cloudkitty"][0])

    def without(component, need):
        def plant(_d, _o, c, _r):
            next(x for x in c if x["name"] == component)["deps"].remove(need)
        plant.__name__ = "%s without %s" % (component, need)
        return plant

    cases = [(no_env, "starts aodh-evaluator without a sitecustomize.py"), (no_mount, "starts ceilometer-polling without"),
             (other_method, "chooses spawn"), (newer_image, "not on Python 3.12"), (next_series, "read the sources again"),
             (new_program, "starts heat-engine, which is not in"), (not_there, "aodh-notifier is listed"),
             (not_asked, "has the python_fork file, and"), (no_liveness, "has no liveness probe"),
             (blind_to_children, "the health check has ended"), (blind_to_pool, "a pool has lost its workers"),
             (no_wait, "does not wait for gnocchi-api"), (always_waits, "waits for gnocchi-api with another"),
             (without("cloudkitty", "gnocchi"), "cloudkitty does not depend on gnocchi"),
             (without("masakari", "nova"), "masakari does not depend on nova"), (without("watcher", "nova"), "watcher does not depend on nova")]
    wrong = ["the files as they are: " + p for p in problems(*inputs)]
    for plant, want in cases:
        planted = copy.deepcopy(inputs)
        plant(*planted)
        found = problems(*planted)
        if not any(want in f for f in found):
            wrong.append("%s: no finding with %r, got %s" % (plant.__name__, want, found[:3]))
    for w in wrong:
        print("SELF-TEST FAIL: " + w)
    print("self-test: %d planted fault(s), %d problem(s)" % (len(cases), len(wrong)))
    return 1 if wrong else 0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    try:
        found = read(Path(args[0] if args else ".").resolve())
    except (OSError, RuntimeError) as e:
        print("FAILED MEASUREMENT: %s" % e)
        return 2
    if "--self-test" in sys.argv:
        return self_test(*found)
    bad = problems(*found)
    for p in bad:
        print("FAIL  " + p)
    if not bad:
        known = list(programs_of(found[3]).values())
        print("ok    %d programs are listed, the %d that need it start their processes with fork; octavia-health-manager is watched; "
              "cloudkitty comes with gnocchi, masakari and watcher with nova" % (len(known), known.count("needs_fork_file")))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
