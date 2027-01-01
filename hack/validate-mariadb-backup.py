#!/usr/bin/env python3
"""A MariaDB backup that failed is never reported as a success, and setting backups up never stops an install (#640).

    hack/validate-mariadb-backup.py [repo-root]

Runs the chart's own two scripts, which hold no template action:

  1. bin/_run_backup.sh.tpl, with stand-ins for the database client, the verification server and backup_mariadb.sh. As
     upstream's does, the stand-in ends with 0 whether the dump failed, the archive went to quarantine, or nobody checked it.
     Only a new archive with its .passed file is a success. What failed runs leave does not pile up, and an archive that was
     there before them stays.
  2. bin/_mariadb_backup_setup.py.tpl, against a stand-in API: what it creates, that it never deletes a claim, that it leaves
     a running or finished first backup alone and replaces a failed one, and that it ends normally when the API refuses.

Counter-check: run_backup.sh without its test for a new archive must accept the quarantined one.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import urllib.error

BIN = "blueprints/mariadb/chart/templates/bin/"
STUB = r'''#!/bin/bash
archive="$MARIADB_BACKUP_BASE_DIR/db/$MARIADB_POD_NAMESPACE/mariadb/archive"
file="$archive/mariadb.openstack.all.2027-01-0${N}T00:00:00Z.tar.gz"
echo called >> "$WORK/calls"
case "$STEP" in
  dump-failed) exit 0 ;;
  script-failed) exit 3 ;;
  cut) echo "not a whole archive" > "$file"; exit 0 ;;
esac
tar czf "$file" -C "$WORK" content
case "$STEP" in
  ok) touch "$file.passed" ;;
  quarantined) mkdir -p "$archive/quarantine"; mv "$file" "$archive/quarantine/" ;;
esac
exit 0
'''
CLIENT = '''#!/bin/bash
[ "$DB" != down ] || exit 1
case "$*" in *"SELECT COUNT"*) echo "$DB" ;; esac
'''


class Shell:
    def __init__(self, source, work):
        self.work = work
        for name, text in (("backup_mariadb.sh", STUB), ("start_verification_server.sh", "#!/bin/bash\n"), ("mariadb", CLIENT)):
            self.write(name, text)
        self.write("run.sh", source.replace("/tmp/", work + "/").replace("/dev/termination-log", work + "/termination"))
        self.write("content", "x")
        self.archive = os.path.join(work, "volume/db/openstack/mariadb/archive")
        os.makedirs(self.archive)

    def write(self, name, text):
        path = os.path.join(self.work, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, 0o755)

    def run(self, step, n, mode="scheduled", db="0"):
        env = dict(os.environ, PATH=self.work + ":" + os.environ["PATH"], WORK=self.work, STEP=step, N=str(n), DB=db,
                   MARIADB_BACKUP_BASE_DIR=self.work + "/volume", MARIADB_POD_NAMESPACE="openstack")
        r = subprocess.run([self.work + "/run.sh", mode], env=env, capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def days(self):
        return sorted(int(f.split("2027-01-0")[1][0]) for f in os.listdir(self.archive) if f.endswith(".tar.gz"))

    def calls(self):
        path = self.work + "/calls"
        return len(open(path).readlines()) if os.path.exists(path) else 0


def shell_problems(source):
    bad = []

    def expect(what, got, want, log=""):
        if got != want:
            bad.append("run_backup.sh: %s: got %r, want %r %s" % (what, got, want, log[-400:]))

    # (step, exit code, days of the archives afterwards)
    table = {
        "a checked archive": [("ok", 0, [1])],
        "an archive in quarantine": [("quarantined", 1, [])],
        "a dump that failed": [("dump-failed", 1, [])],
        "an archive nobody checked": [("unchecked", 1, [1])],
        "a script that failed": [("script-failed", 1, [])],
        "failed runs do not pile up": [("unchecked", 1, [1]), ("unchecked", 1, [1, 2]), ("unchecked", 1, [2, 3]), ("ok", 0, [3, 4]),
                                       ("ok", 0, [3, 4, 5])],
        "an archive that was cut off is removed": [("cut", 1, [1]), ("ok", 0, [2])],
        "a checked archive survives failures": [("ok", 0, [1]), ("unchecked", 1, [1, 2]), ("cut", 1, [1, 2, 3]),
                                                ("quarantined", 1, [1, 2])],
    }
    for what, steps in table.items():
        with tempfile.TemporaryDirectory() as d:
            sh = Shell(source, d)
            for n, (step, code, days) in enumerate(steps, 1):
                got, log = sh.run(step, n)
                expect("%s, run %d" % (what, n), (got, sh.days()), (code, days), log)
                if code and not os.path.exists(d + "/termination"):
                    bad.append("run_backup.sh: %s, run %d: no reason for `kubectl describe pod`" % (what, n))
    with tempfile.TemporaryDirectory() as d:
        sh = Shell(source, d)
        sh.run("unchecked", 9)
        os.unlink(d + "/volume/.krateo-backup-known")      # from now on it is an archive that was there before
        for n in (1, 2, 3):
            sh.run("unchecked", n)
        expect("an unchecked archive from before the failures stays", 9 in sh.days(), True)
    with tempfile.TemporaryDirectory() as d:
        sh = Shell(source, d)
        expect("first, the database is down", (sh.run("ok", 1, "first", "down")[0], sh.calls()), (1, 0))
        expect("first, noted in the database but no archive", (sh.run("ok", 1, "first", "1")[0], sh.calls()), (0, 1))
        expect("first, done before", (sh.run("ok", 2, "first", "1")[0], sh.calls()), (0, 1))
        expect("first, an archive of another database", (sh.run("ok", 3, "first", "0")[0], sh.calls()), (0, 2))
    return bad


CLAIM = {"metadata": {"name": "mariadb-backup-data"}, "spec": {"resources": {"requests": {"storage": "5Gi"}}}}
PVC = "/api/v1/namespaces/openstack/persistentvolumeclaims/mariadb-backup-data"
JOB = "/apis/batch/v1/namespaces/openstack/jobs/mariadb-first-backup"
CRON = "/apis/batch/v1/namespaces/openstack/cronjobs/mariadb-backup"


def setup(source, objects, refuse=(), slow=0):
    """Run the setup script with these objects in the API, each call taking `slow` seconds; returns (the calls that write,
    sleeps, log, seconds)."""
    objects, writes, sleeps, clock = dict(objects), [], [], [0]
    body, end = source.rsplit("\nmain()\nsys.exit(0)", 1)
    if end.strip():
        sys.exit("FAIL: %s does not end with main() and sys.exit(0)" % BIN)
    script = types.ModuleType("setup_script")
    exec(compile(body, "mariadb_backup_setup.py", "exec"), script.__dict__)

    def sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    def call(method, path, body=None, content=None):
        clock[0] += slow
        if method in refuse:
            raise urllib.error.HTTPError(path, 403, "refused", {}, None)
        if method == "GET":
            if path not in objects:
                raise urllib.error.HTTPError(path, 404, "not found", {}, None)
            return json.loads(json.dumps(objects[path]))
        writes.append((method, path, body))
        if method == "DELETE":
            objects.pop(path)
        elif method == "POST":
            objects[path + "/" + body["metadata"]["name"]] = body
        return {}

    script.call = call
    script.time = types.SimpleNamespace(sleep=sleep, monotonic=lambda: clock[0])
    kept, out = dict(os.environ), io.StringIO()
    os.environ.update(NAMESPACE="openstack", CLAIM=json.dumps(CLAIM))
    try:
        with contextlib.redirect_stdout(out):
            script.main()
    finally:
        os.environ.clear()
        os.environ.update(kept)
    return writes, len(sleeps), out.getvalue(), clock[0]


def setup_problems(source):
    bad = []
    cron = {CRON: {"metadata": {"name": "mariadb-backup", "uid": "u1"}, "spec": {"jobTemplate": {
        "metadata": {"labels": {"application": "mariadb-backup"}},
        "spec": {"template": {"spec": {"containers": [{"name": "mariadb-backup", "args": ["scheduled"]}]}}}}}}}
    claim = {PVC: {"metadata": {"name": "mariadb-backup-data"}, "spec": CLAIM["spec"], "status": {"phase": "Pending"}}}
    small = {PVC: {"metadata": {}, "spec": {"resources": {"requests": {"storage": "1Gi"}}}}}

    def job(**status):
        return {JOB: {"metadata": {}, "status": status}}

    failed = job(conditions=[{"type": "Failed", "status": "True"}])
    claims, jobs = PVC.rsplit("/", 1)[0], JOB.rsplit("/", 1)[0]
    table = [
        ("a new install", cron, (), [("POST", claims), ("POST", jobs)], 0),
        ("the claim is there, unbound", {**cron, **claim}, (), [("POST", jobs)], 0),
        ("the first backup runs", {**cron, **claim, **job(active=1)}, (), [], 0),
        ("the first backup is done", {**cron, **claim, **job(conditions=[{"type": "Complete", "status": "True"}])}, (), [], 0),
        ("the first backup failed", {**cron, **claim, **failed}, (), [("DELETE", JOB), ("POST", jobs)], 0),
        ("a larger claim", {**cron, **small, **job(active=1)}, (), [("PATCH", PVC)], 0),
        ("a larger claim, refused", {**cron, **small}, ("PATCH",), [("POST", jobs)], 0),
        ("the API refuses everything", cron, ("GET", "POST"), [], 11),
        ("no CronJob", claim, (), [], 11),
    ]
    for what, objects, refuse, want, sleeps in table:
        try:
            writes, slept, log, _ = setup(source, objects, refuse)
        except Exception as e:  # noqa: BLE001 - it must never fail
            bad.append("mariadb_backup_setup.py: %s: ended with %s: %s" % (what, type(e).__name__, e))
            continue
        if ([w[:2] for w in writes], slept) != (want, sleeps):
            bad.append("mariadb_backup_setup.py: %s: got %s and %d pauses, want %s and %d" % (what, [w[:2] for w in writes], slept, want, sleeps))
        if sleeps and "BACKUP NOT SET UP" not in log:
            bad.append("mariadb_backup_setup.py: %s: the log does not say so" % what)
        for method, path, body in writes:
            if (method, path) == ("POST", jobs):
                owner, spec = body["metadata"]["ownerReferences"][0], body["spec"]
                if spec["template"]["spec"]["containers"][0]["args"] != ["first"] or not spec.get("activeDeadlineSeconds") \
                        or owner["uid"] != "u1" or owner.get("controller"):
                    bad.append("mariadb_backup_setup.py: %s: the first backup is %s" % (what, json.dumps(body)))
    # core-provider stops a hook after 900 seconds. Without a CronJob every attempt fails, here after three calls.
    log, seconds = setup(source, claim, slow=100)[2:]
    if "BACKUP NOT SET UP" not in log or seconds > 600:
        bad.append("mariadb_backup_setup.py: a slow API: ended after %d seconds, want 600 at most, and a log that says so" % seconds)
    return bad


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    shell = open(os.path.join(root, BIN, "_run_backup.sh.tpl")).read()
    python = open(os.path.join(root, BIN, "_mariadb_backup_setup.py.tpl")).read()
    if "{{" in shell + python:
        sys.exit("FAIL: a script holds a template action: this gate runs them unrendered")
    bad = shell_problems(shell) + setup_problems(python)
    test = '[ -n "${new}" ] || failed'
    if shell.count(test) != 1:
        sys.exit("FAIL: the test for a new archive was not found, so the counter-check cannot run")
    with tempfile.TemporaryDirectory() as d:
        if Shell(shell.replace(test, '[ -n "${new}" ] || say'), d).run("quarantined", 1)[0] != 0:
            bad.append("counter-check: without the test for a new archive the quarantined one is refused as well")
    for b in bad:
        print("FAIL: " + b)
    if bad:
        sys.exit(1)
    print("OK: only a new, checked archive is a backup, and setting backups up ends normally whatever the API answers")


main()
