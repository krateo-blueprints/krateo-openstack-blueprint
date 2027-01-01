#!/usr/bin/env python3
"""A MariaDB backup that failed is never reported as a success, and setting backups up never stops an install (#640).

    hack/validate-mariadb-backup.py [repo-root]

Runs the chart's own two scripts, which hold no template action:

  1. bin/_run_backup.sh.tpl, with stand-ins for the database client, the verification server and backup_mariadb.sh. As
     upstream's does, the stand-in ends with 0 whether the dump failed, the archive went to quarantine, or nobody checked it.
     Only a new archive with its .passed file is a success. What failed runs leave does not pile up, and an archive that was
     there before them stays. Each stand-in database remembers whether it was backed up.
  2. the same script with the real functions of helm-toolkit's backup_main.sh, which delete archives by age, over more nights than
     days_to_keep: the archives of an earlier database stay, and so does the last checked one while others fail.
  3. bin/_mariadb_backup_setup.py.tpl, against a stand-in API: what it creates, that it never deletes a claim, that it leaves
     a running or finished first backup alone and replaces a failed one, and that it ends normally when the API refuses.

Counter-checks: run_backup.sh without its test for a new archive must accept the quarantined one; a database that claims it was
backed up before must lose the earlier archives; and without the pause in deleting, the last checked archive must go.
"""
import contextlib
import datetime
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import urllib.error

BIN = "blueprints/mariadb/chart/templates/bin/"
MAIN = "charts/helm-toolkit/templates/scripts/db-backup-restore/_backup_main.sh.tpl"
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
# Upstream's own backup_databases, with a dump and a check that do what CHECK says.
REAL = r"""#!/bin/bash
source "$WORK/backup_main.sh"
export DB_NAME=mariadb DB_NAMESPACE="$MARIADB_POD_NAMESPACE" LOCAL_DAYS_TO_KEEP="$MARIADB_LOCAL_BACKUP_DAYS_TO_KEEP" REMOTE_BACKUP_ENABLED=false
export ARCHIVE_DIR="$MARIADB_BACKUP_BASE_DIR/db/$MARIADB_POD_NAMESPACE/mariadb/archive"
dump_databases_to_directory() { echo "$DB" > "$1/content"; }
verify_databases_backup_archives() {
  local f
  [ "$STEP" != unchecked ] || return 1
  for f in "$ARCHIVE_DIR"/*.tar.gz; do
    [ ! -f "$f.passed" ] || continue
    if [ "$STEP" = ok ]; then touch "$f.passed"; else mkdir -p "$ARCHIVE_DIR/quarantine"; mv "$f" "$ARCHIVE_DIR/quarantine/"; fi
  done
}
backup_databases all
"""
# DB is the name of the database that answers. Its file is there once it has the table, and holds the rows.
CLIENT = """#!/bin/bash
[ "$DB" != down ] || exit 1
state="$WORK/database-$DB"
case "$*" in
  *information_schema.tables*) [ "$DB" = odd ] || { [ -f "$state" ] && echo 1 || echo 0; } ;;
  *"CREATE TABLE"*) touch "$state" ;;
  *"WHERE id = 2"*) grep -c 2 "$state" ;;
  *"VALUES (2)"*) echo 2 > "$state" ;;
  *) echo "a statement this stand-in does not know: $*" >&2; exit 9 ;;
esac
"""


class Shell:
    def __init__(self, source, work, backup=STUB, main=""):
        self.work = work
        for name, text in (("backup_mariadb.sh", backup), ("backup_main.sh", main), ("start_verification_server.sh", "#!/bin/bash\n"), ("mariadb", CLIENT)):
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

    def run(self, step, n, mode="scheduled", db="a", keep=3):
        env = dict(os.environ, PATH=self.work + ":" + os.environ["PATH"], WORK=self.work, STEP=step, N=str(n), DB=db,
                   MARIADB_LOCAL_BACKUP_DAYS_TO_KEEP=str(keep),
                   MARIADB_BACKUP_BASE_DIR=self.work + "/volume", MARIADB_POD_NAMESPACE="openstack")
        r = subprocess.run([self.work + "/run.sh", mode], env=env, capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def days(self):
        return sorted(int(f.split("2027-01-0")[1][0]) for f in os.listdir(self.archive) if f.endswith(".tar.gz"))

    def aside(self):
        """The archives in each archive-before-* folder, without their .passed files."""
        base = os.path.dirname(self.archive)
        return [sorted(f for f in os.listdir(os.path.join(base, d)) if f.endswith(".tar.gz"))
                for d in sorted(os.listdir(base)) if d.startswith("archive-before-")]

    def reason(self):
        with open(self.work + "/termination") as f:
            return f.read()

    def night(self):
        """A day passes: every archive in archive/ becomes one day older."""
        for f in sorted(os.listdir(self.archive)):
            day = re.search(r"\d{4}-\d\d-\d\d", f)
            if day:
                older = datetime.date.fromisoformat(day.group()) - datetime.timedelta(days=1)
                os.rename(os.path.join(self.archive, f), os.path.join(self.archive, f.replace(day.group(), str(older))))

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
        open(d + "/database-a", "w").write("2")
        expect("first, noted in the database but no archive", (sh.run("ok", 1, "first")[0], sh.calls()), (0, 1))
        expect("first, done before", (sh.run("ok", 2, "first")[0], sh.calls()), (0, 1))
        for db in ("down", "odd"):
            expect("the database gives no clear answer (%s)" % db, (sh.run("ok", 2, db=db)[0], sh.days(), sh.aside()), (1, [1], []))
    for mode in ("first", "scheduled"):
        with tempfile.TemporaryDirectory() as d:
            sh = Shell(source, d)
            sh.run("ok", 1, "first")
            sh.run("quarantined", 2)
            code, log = sh.run("ok", 3, mode, "b")
            old = ["mariadb.openstack.all.2027-01-01T00:00:00Z.tar.gz"]
            expect("%s, archives of another database" % mode, (code, sh.days(), sh.aside()), (0, [3], [old]), log)
            folder = os.path.join(os.path.dirname(sh.archive), [f for f in os.listdir(os.path.dirname(sh.archive)) if "before" in f][0])
            expect("%s, its .passed file and its quarantine went along" % mode, (os.path.exists(os.path.join(folder, old[0] + ".passed")),
                   len(os.listdir(folder + "/quarantine"))), (True, 1))
            expect("%s, a good run says what the old archives take" % mode, "WARNING: Archives of an earlier database" in log
                   and "WARNING" in sh.reason(), True, log)
            code, log = sh.run("dump-failed", 4, db="b")
            expect("%s, a failed run says it too" % mode, (code, "Archives of an earlier database" in sh.reason()), (1, True), log)
            expect("%s, they are moved once" % mode, (sh.run("ok", 5, db="b")[0], sh.days(), sh.aside()), (0, [3, 5], [old]))
    return bad


def nights_problems(source, main):
    bad = []

    def nights(steps, text=source, known=False, keep=3):
        """One night per (database, step). Returns what each archive in archive/ and in the folders set aside came from."""
        with tempfile.TemporaryDirectory() as d:
            sh = Shell(text, d, REAL, main)
            if known:
                open(d + "/database-b", "w").close()
            codes = []
            for n, (db, step) in enumerate(steps, 1):
                sh.night()
                code, log = sh.run(step, n, db=db, keep=keep)
                codes.append(code)

            def made_by(folder):
                return sorted(subprocess.run(["tar", "xzOf", os.path.join(folder, f), "content"], capture_output=True, text=True).stdout.strip()
                              for f in os.listdir(folder) if f.endswith(".tar.gz"))
            base = os.path.dirname(sh.archive)
            aside = [x for f in sorted(os.listdir(base)) if f.startswith("archive-before-") for x in made_by(os.path.join(base, f))]
            return codes, made_by(sh.archive), aside, log[-600:]

    after = [("a", "ok")] * 2 + [("b", "ok")] * 6
    codes, now, aside, log = nights(after)
    if (codes, now, aside) != ([0] * 8, ["b"] * 3, ["a"] * 2):
        bad.append("six nights after a reinstall: exit codes %s, archive/ holds %s, set aside %s; want the three newest of b, and both of a. %s"
                   % (codes, now, aside, log))
    codes, now, aside, log = nights(after, known=True)
    if "a" in now + aside:
        bad.append("counter-check: a database that was backed up before keeps the archives of the other one too, so the row above proves nothing")
    failing = [("a", "ok"), ("a", "unchecked"), ("a", "quarantined")]
    codes, now, aside, log = nights(failing, keep=2)
    if (codes, now) != ([0, 1, 1], ["a"]):
        bad.append("days_to_keep 2, one unchecked and one bad night: exit codes %s, archive/ holds %s, want the checked archive. %s" % (codes, now, log))
    line = "export MARIADB_LOCAL_BACKUP_DAYS_TO_KEEP=0"
    if source.count(line) != 1:
        sys.exit("FAIL: the pause in deleting was not found, so its counter-check cannot run")
    codes, now, aside, log = nights(failing, source.replace(line, ":"), keep=2)
    if now:
        bad.append("counter-check: without the pause in deleting the checked archive stays too, so the row above proves nothing")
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

    def job(owner="u1", **status):
        return {JOB: {"metadata": {"ownerReferences": [{"uid": owner}]}, "status": status}}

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
        ("a Job of a removed CronJob", {**cron, **claim, **job(owner="old", active=1)}, (), [], 11),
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
    # core-provider stops a hook after 900 seconds. Without a CronJob every attempt fails, here after two calls.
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
    lines = open(os.path.join(root, MAIN)).read().split("\n")
    first, last = lines.index("#!/bin/bash"), max(n for n, text in enumerate(lines) if text == "{{- end }}")
    main_text = "\n".join(lines[first:last])
    if "{{" in main_text:
        sys.exit("FAIL: backup_main.sh holds a template action: this gate runs it unrendered")
    bad = shell_problems(shell) + nights_problems(shell, main_text) + setup_problems(python)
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
