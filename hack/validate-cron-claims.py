#!/usr/bin/env python3
"""A claim that a CronJob mounts is also mounted by something that runs at install (issue #640).

    hack/validate-cron-claims.py [repo-root]

On a WaitForFirstConsumer StorageClass a claim stays Pending until a pod that mounts it is scheduled, and a Pending
claim keeps its component Ready=False. MariaDB's backup claim had no user but the backup CronJob, so with backups on
a fresh install stopped after the first tier until the first scheduled run.

Every chart with a claim or a CronJob template is rendered with its manifests.pvc_* and manifests.cron_job_* switches
on, and with volume.backup.enabled and conf.backup.enabled. For every claim in the render that a CronJob mounts, a
Deployment, StatefulSet, DaemonSet or install hook Job must mount it too (a pre-delete or test hook does not count: it
runs too late or never). The Jobs of that render are also held to hack/validate-job-hooks.py's rules, which renders
manifests.job_* switches only and so does not see a Job behind a cron_job_* switch.

Planted control, run every time: mariadb without templates/job-first-backup.yaml must fail, naming
mariadb-backup-data. A second control: mariadb with the CronJob on and conf.backup.enabled off must not render.

Fails when helm or PyYAML is missing, when a chart does not render, and when no claim mounted by a CronJob was found.
"""
import importlib.util
import shutil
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
    hook = str(((doc.get("metadata") or {}).get("annotations") or {}).get("helm.sh/hook", ""))
    return not hook or "post-install" in hook or "pre-install" in hook


def check(docs):
    """Return (claims a CronJob mounts, failures)."""
    claims = {d["metadata"]["name"] for d in docs if d.get("kind") == "PersistentVolumeClaim"}
    cron, install = {}, set()
    for d in docs:
        kind, name = d.get("kind"), (d.get("metadata") or {}).get("name")
        if kind == "CronJob":
            for claim in claims_of(d["spec"]["jobTemplate"]["spec"]["template"]["spec"]):
                cron.setdefault(claim, []).append(name)
        elif kind in job_hooks.WORKLOADS and runs_at_install(d):
            install |= claims_of(d["spec"]["template"]["spec"])
    measured = sorted(claims & set(cron))
    failures = [f"claim {c} is mounted only by CronJob {', '.join(cron[c])}: it stays Pending on a "
                f"WaitForFirstConsumer class until the first scheduled run" for c in measured if c not in install]
    return measured, failures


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
        planted = work / "planted" / "mariadb" / "chart"
        shutil.copytree(mariadb, planted)
        (planted / "templates" / "job-first-backup.yaml").unlink()
        _, problems = check(render(planted, toolkit, work / "p", switches(planted)))
        if not any("mariadb-backup-data" in p for p in problems):
            failures.append("planted control: the claim without the first-backup Job was not reported")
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
    print(f"OK: {measured} claim(s) mounted by a CronJob, each also mounted at install")
    return 0


if __name__ == "__main__":
    sys.exit(main())
