#!/usr/bin/env python3
"""A claim that only a CronJob needs cannot hold up an install (issue #640).

    hack/validate-cron-claims.py [repo-root]

core-provider reports a component not ready while a claim of its Helm release is Pending, and Helm waits for a hook Job. So with
a claim in the release whose only user is a CronJob, or a hook Job that mounts it, an install stops when the claim cannot
bind: on a WaitForFirstConsumer class until the first scheduled run, with a wrong class or a full quota for ever.
MariaDB's backup claim did the first in 0.3.89.

Every chart with a claim or a CronJob template is rendered with its manifests.pvc_* and manifests.cron_job_* switches
on, and with volume.backup.enabled and conf.backup.enabled. For every claim a CronJob mounts:

  1. in the release, it is also mounted by a Deployment, StatefulSet or DaemonSet, which needs it anyway;
  2. outside the release, a hook Job is given it as JSON (env CLAIM) and creates it, and no install hook mounts it.

The Jobs of that render are also held to hack/validate-job-hooks.py's rules, which renders manifests.job_* switches only and
so does not see a Job behind a cron_job_* switch.

Planted controls, run every time on mariadb's render: the claim back in the release, a hook Job that mounts it, and no Job
that creates it must each fail. And mariadb with the CronJob on and conf.backup.enabled off must not render.

Fails when helm or PyYAML is missing, when a chart does not render, and when no claim mounted by a CronJob was found.
"""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("ERROR: PyYAML is required")

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("job_hooks", HERE / "validate-job-hooks.py")
job_hooks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(job_hooks)


def switches(chart: Path):
    values = yaml.safe_load((chart / "values.yaml").read_text()) or {}
    manifests = values.get("manifests") or {}
    args = []
    for key, value in sorted(manifests.items()):
        if key.startswith(("pvc_", "cron_job_")) and isinstance(value, bool):
            args += ["--set", f"manifests.{key}=true"]
    return args + ["--set", "volume.backup.enabled=true", "--set", "conf.backup.enabled=true"]


def claims_of(pod):
    return {v["persistentVolumeClaim"]["claimName"] for v in (pod or {}).get("volumes") or []
            if "persistentVolumeClaim" in v}


def runs_at_install(doc):
    """An install or upgrade hook: Helm waits for it."""
    hook = str(((doc.get("metadata") or {}).get("annotations") or {}).get("helm.sh/hook", ""))
    return any(h in hook for h in ("pre-install", "post-install", "pre-upgrade", "post-upgrade"))


def check(docs):
    """Return (claims a CronJob mounts, failures)."""
    released = {d["metadata"]["name"] for d in docs if d.get("kind") == "PersistentVolumeClaim"}
    cron, lasting, hooks, created = {}, set(), {}, set()
    for d in docs:
        kind, name = d.get("kind"), (d.get("metadata") or {}).get("name")
        if kind == "CronJob":
            for claim in claims_of(d["spec"]["jobTemplate"]["spec"]["template"]["spec"]):
                cron.setdefault(claim, []).append(name)
        elif kind in ("Deployment", "StatefulSet", "DaemonSet"):
            lasting |= claims_of(d["spec"]["template"]["spec"])
        elif kind == "Job" and runs_at_install(d):
            pod = d["spec"]["template"]["spec"]
            for claim in claims_of(pod):
                hooks.setdefault(claim, []).append(name)
            for c in pod.get("containers") or []:
                created |= {json.loads(e["value"])["metadata"]["name"] for e in c.get("env") or []
                            if e.get("name") == "CLAIM" and e.get("value")}
    failures = []
    for claim, names in sorted(cron.items()):
        if claim in lasting:
            continue
        if claim in released:
            failures.append(f"claim {claim} is in the release and only CronJob {', '.join(names)} needs it: while it is "
                            "Pending the component is not ready")
        elif claim not in created:
            failures.append(f"claim {claim}, mounted by CronJob {', '.join(names)}, is created by nothing in this chart")
        if claim in hooks:
            failures.append(f"hook Job {', '.join(hooks[claim])} mounts claim {claim}: Helm waits for it, also when the claim "
                            "never binds")
    return sorted(cron), failures


def render(chart: Path, toolkit: Path, workdir: Path, extra):
    return job_hooks.render(chart, toolkit, chart.parent.name, workdir, extra)


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    toolkit = root / "charts" / "helm-toolkit"
    failures, measured = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for chart in sorted(root.glob("blueprints/*/chart")):
            texts = [p.read_text() for p in chart.glob("templates/*.yaml")]
            if not any("kind: PersistentVolumeClaim" in t or "kind: CronJob" in t for t in texts):
                continue
            component = chart.parent.name
            try:
                docs = render(chart, toolkit, work, switches(chart))
            except RuntimeError as exc:
                failures.append(f"{component}: does not render: {exc}")
                continue
            claims, problems = check(docs)
            measured += len(claims)
            for claim in claims:
                print(f"{component}: claim {claim} is mounted by a CronJob")
            _, job_problems = job_hooks.check(component, docs)
            failures += [f"{component}: {p}" for p in problems + job_problems]

        mariadb = root / "blueprints" / "mariadb" / "chart"
        name = "mariadb-backup-data"
        docs = render(mariadb, toolkit, work / "p", switches(mariadb))
        pod = next(d for d in docs if d.get("kind") == "CronJob")["spec"]["jobTemplate"]["spec"]["template"]
        planted = {
            "the claim in the release": (docs + [{"kind": "PersistentVolumeClaim", "metadata": {"name": name}}], "is in the release"),
            "a hook Job that mounts it": (docs + [{"kind": "Job", "metadata": {
                "name": "planted", "annotations": {"helm.sh/hook": "post-install"}}, "spec": {"template": pod}}], "Job planted mounts"),
            "nobody who creates it": ([d for d in docs if d.get("kind") != "Job"], "created by nothing"),
        }
        for what, (changed, want) in planted.items():
            if not any(name in p and want in p for p in check(changed)[1]):
                failures.append(f"planted control: {what} was not reported")
        try:
            render(mariadb, toolkit, work / "r", switches(mariadb) + ["--set", "conf.backup.enabled=false"])
            failures.append("control: the backup CronJob rendered with conf.backup.enabled false")
        except RuntimeError as exc:
            if "needs conf.backup.enabled" not in str(exc):
                failures.append(f"control: refused for another reason: {exc}")

    if not measured:
        failures.append("no claim mounted by a CronJob was found: nothing was measured")
    if failures:
        print("FAILED:\n  " + "\n  ".join(failures))
        return 1
    print(f"OK: {measured} claim(s) mounted by a CronJob, none of which can hold up an install")
    return 0


if __name__ == "__main__":
    sys.exit(main())
