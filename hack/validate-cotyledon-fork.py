#!/usr/bin/env python3
"""The metering workers are started again when they end, and CloudKitty and Watcher come with the service they read.

    hack/validate-cotyledon-fork.py [repo root] [--self-test]

  1. Every container that starts one of PROGRAMS, on or off by default, makes Python start worker processes with fork: PYTHONPATH
     names a directory with a sitecustomize.py from a ConfigMap of the chart, and Python, started with that file, has
     chosen fork. These programs start their workers with cotyledon, which takes Python's default. Since 3.14 that is
     forkserver: an ended worker is then never started again, and no worker prints anything below WARNING. In the 2026.2 test
     cloudkitty's processor lost its worker when gnocchi refused a connection, and nothing was rated from then on.
  2. gnocchi-metricd uses cotyledon as well and needs no such file while its image is on Ubuntu 24.04 (Python 3.12, fork by
     default). With any other image this fails: give it the file then.
  3. cloudkitty's processor waits for the gnocchi-api Service when its collector or its fetcher is gnocchi, and only then.
  4. In the umbrella cloudkitty depends on gnocchi, and watcher on nova, whose machines are its model.

--self-test plants a fault for each rule in the rendered objects and expects it to be found.
Fails when PyYAML or helm is missing, when a chart does not render, and when a program is found nowhere (no input is not a pass).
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

# program: the workloads that start it. Read from the 2026.2 sources: every user of cotyledon.ServiceManager that does
# not pass mp_context. octavia-worker does, and so does oslo.service for all the others.
PROGRAMS = {
    "aodh-evaluator": {"Deployment/aodh-evaluator"},
    "aodh-listener": {"Deployment/aodh-listener"},
    "aodh-notifier": {"Deployment/aodh-notifier"},
    "ceilometer-agent-notification": {"Deployment/ceilometer-notification"},
    "ceilometer-polling": {"Deployment/ceilometer-central", "DaemonSet/ceilometer-compute", "DaemonSet/ceilometer-ipmi"},
    "cloudkitty-processor": {"StatefulSet/cloudkitty-processor"},
}
FORK_BY_DEFAULT = {"gnocchi-metricd": {"DaemonSet/gnocchi-metricd"}}
PYTHON_312 = re.compile(r"ubuntu[-_]noble")
EXTRA = {"ceilometer": ["--set", "manifests.daemonset_ipmi=true"]}
OTHER_COLLECTOR = ["--set", "conf.cloudkitty.collect.collector=prometheus", "--set", "conf.cloudkitty.fetcher.backend=prometheus"]
NEEDS = {"cloudkitty": "gnocchi", "watcher": "nova"}


def configmaps(docs):
    return {d["metadata"]["name"]: d.get("data") or {} for d in docs if d.get("kind") == "ConfigMap"}


def mounted(pod, cont, maps):
    """{path in the container: text} of every file mounted from a ConfigMap with a subPath."""
    vols = {v["name"]: (v.get("configMap") or {}).get("name") for v in pod.get("volumes") or []}
    return {m["mountPath"]: maps.get(vols.get(m["name"]), {}).get(m["subPath"])
            for m in cont.get("volumeMounts") or [] if m.get("subPath") and vols.get(m["name"])}


def starts(cont, files, program):
    """Whether the container's command, or a mounted script it names, starts the program."""
    command = [str(c) for c in (cont.get("command") or []) + (cont.get("args") or [])]
    if program in [os.path.basename(c) for c in command[:1]]:
        return True
    line = re.compile(r"^\s*(?:exec\s+)?%s(?:\s|$)" % re.escape(program), re.M)
    return any(line.search(files[c] or "") for c in command if c in files)


def chosen(text):
    """The start method Python has chosen after reading this sitecustomize.py; "None" when it chose nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "sitecustomize.py").write_text(text)
        r = subprocess.run([sys.executable, "-c", "import multiprocessing as m; print(m.get_start_method(allow_none=True))"],
                           capture_output=True, text=True, cwd=tmp, env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": tmp})
    return (r.stdout.strip() or "nothing") if r.returncode == 0 else "error: " + r.stderr.strip()[-120:]


def workers(docs):
    """(faults, {program: workloads found}) of rules 1 and 2."""
    bad, found, maps = [], {}, configmaps(docs)
    for d in docs:
        if d.get("kind") not in ("Deployment", "StatefulSet", "DaemonSet"):
            continue
        where, pod = "%s/%s" % (d["kind"], d["metadata"]["name"]), d["spec"]["template"]["spec"]
        for cont in pod.get("containers") or []:
            files = mounted(pod, cont, maps)
            for program in [*PROGRAMS, *FORK_BY_DEFAULT]:
                if not starts(cont, files, program):
                    continue
                found.setdefault(program, set()).add(where)
                if program in FORK_BY_DEFAULT:
                    if not PYTHON_312.search(cont["image"]):
                        bad.append("%s starts %s from %s, which is not on Python 3.12: it needs the python_fork file" % (where, program, cont["image"]))
                    continue
                path = [e.get("value") for e in cont.get("env") or [] if e.get("name") == "PYTHONPATH"]
                text = files.get("%s/sitecustomize.py" % path[0]) if path else None
                if not text:
                    bad.append("%s starts %s without a sitecustomize.py on PYTHONPATH: a worker that ends is never started again" % (where, program))
                elif chosen(text) != "fork":
                    bad.append("%s starts %s and its sitecustomize.py chooses %s, not fork" % (where, program, chosen(text)))
    return bad, found


def missing(found):
    return ["%s was found in %s, want %s" % (p, sorted(found.get(p, [])), sorted(want))
            for p, want in {**PROGRAMS, **FORK_BY_DEFAULT}.items() if found.get(p, set()) != want]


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
    charts = ["aodh", "ceilometer", "cloudkitty", "gnocchi"]
    with tempfile.TemporaryDirectory() as tmp:
        def render(chart, extra):
            return job_hooks.render(root / "blueprints" / chart / "chart", root / "charts" / "helm-toolkit", chart, Path(tmp), extra)
        docs = {c: render(c, EXTRA.get(c, [])) for c in charts}
        other = render("cloudkitty", OTHER_COLLECTOR)
    return docs, other, yaml.safe_load((root / "blueprints/openstack/chart/values.yaml").read_text())["components"]


def problems(docs, other, components):
    bad, found = workers([d for c in docs.values() for d in c])
    return bad + missing(found) + waiting(docs["cloudkitty"], other) + umbrella(components)


def self_test(docs, other, components):
    def containers(d, name):
        return [c for x in d for o in d[x] if o.get("kind") in ("Deployment", "StatefulSet", "DaemonSet") and o["metadata"]["name"] == name
                for c in o["spec"]["template"]["spec"]["containers"]]

    def no_env(d, _o, _c):
        for c in containers(d, "aodh-evaluator"):
            c.pop("env")

    def no_mount(d, _o, _c):
        for c in containers(d, "ceilometer-compute"):
            c["volumeMounts"] = [m for m in c["volumeMounts"] if m.get("subPath") != "sitecustomize.py"]

    def other_method(d, _o, _c):
        for o in d["cloudkitty"]:
            if "sitecustomize.py" in (o.get("data") or {}) and o["kind"] == "ConfigMap":
                o["data"]["sitecustomize.py"] = o["data"]["sitecustomize.py"].replace('("fork")', '("spawn")')

    def newer_image(d, _o, _c):
        for c in containers(d, "gnocchi-metricd"):
            c["image"] = c["image"].replace("noble", "resolute")

    def not_there(d, _o, _c):
        d["aodh"] = [o for o in d["aodh"] if o["metadata"]["name"] != "aodh-notifier"]

    def no_wait(d, o, _c):
        d["cloudkitty"] = [x for x in d["cloudkitty"] if x.get("kind") != "StatefulSet"] + [x for x in o if x.get("kind") == "StatefulSet"]

    def always_waits(d, o, _c):
        o[:] = copy.deepcopy(d["cloudkitty"])

    def no_gnocchi(_d, _o, c):
        next(x for x in c if x["name"] == "cloudkitty")["deps"].remove("gnocchi")

    def no_nova(_d, _o, c):
        next(x for x in c if x["name"] == "watcher")["deps"].remove("nova")

    cases = [(no_env, "aodh-evaluator without a sitecustomize.py"), (no_mount, "ceilometer-compute starts ceilometer-polling without"),
             (other_method, "chooses spawn"), (newer_image, "not on Python 3.12"), (not_there, "aodh-notifier was found in []"),
             (no_wait, "does not wait for gnocchi-api"), (always_waits, "waits for gnocchi-api with another"),
             (no_gnocchi, "cloudkitty does not depend on gnocchi"), (no_nova, "watcher does not depend on nova")]
    wrong = ["the files as they are: " + p for p in problems(docs, other, components)]
    for plant, want in cases:
        planted = copy.deepcopy((docs, other, components))
        plant(*planted)
        found = problems(*planted)
        if not any(want in f for f in found):
            wrong.append("%s: no finding with %r, got %s" % (plant.__name__, want, found))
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
        print("ok    %d program(s) start their workers with fork; cloudkitty waits for gnocchi; watcher comes with nova" % len(PROGRAMS))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
