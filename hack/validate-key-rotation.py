#!/usr/bin/env python3
"""Rotating Keystone's keys never makes a stored credential unreadable, and a rotation that did nothing is a failed Job.

    hack/validate-key-rotation.py [repo-root]

Found live: keystone-credential-rotate reported success and rotated nothing. Its pod had no Fernet keys, keystone-manage
stopped at that, and the script ignored the exit code. Behind it is a worse case. Keystone keeps three credential keys, so
each rotation drops one, and a credential still encrypted with a dropped key is lost for good.

1. Mounts. The CronJob has what the API pod has of the Fernet keys and the database's client certificates, from the same
   Secrets, at the defaults and with tls.oslo_db. Each CronJob's account may get and update its own Secret and no other. A failed attempt keeps its pod (restartPolicy Never). Both rotation CronJobs stay off by default.
2. Behaviour. The RENDERED fernet-manage.py runs against a stand-in Kubernetes API and a stand-in keystone-manage with
   Keystone's own rules (three keys, the highest encrypts, 0 is next, no rotation while a credential is on an older key).
   API pods that still have the old keys write a credential during every wait.
   The CronJob gives the script its two times under the names it reads, and a time that is no whole number is refused.
3. Planted faults. The same scenarios run on the script with one protection taken out at a time, and must fail.
"""
import contextlib
import copy
import io
import os
import pathlib
import pwd
import shutil
import subprocess
import sys
import tempfile
import types

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
MARK = "openstack.krateo.io/credential-migrate-pending"
ON = ["--set", "manifests.cron_credential_rotate=true", "--set", "manifests.cron_fernet_rotate=true"]
TLS = ["--set", "tls.oslo_db=true", "--set", "endpoints.oslo_db.host_fqdn_override.default.tls.issuerRef.name=gate"]


def template(*args):
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp) / "chart"
        shutil.copytree(ROOT / "blueprints/keystone/chart", work)
        cy = work / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
        shutil.copytree(ROOT / "charts/helm-toolkit", work / "charts/helm-toolkit", dirs_exist_ok=True)
        return subprocess.run(["helm", "template", "gate", str(work), "--kube-version", "1.36.0", *args], capture_output=True, text=True)


def render(*args):
    out = template(*args)
    if out.returncode != 0:
        print("FAILED MEASUREMENT: keystone does not render with %s: %s" % (" ".join(args), out.stderr[-500:]))
        sys.exit(2)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def one(docs, kind, name):
    found = [d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name]
    if len(found) != 1:
        print("FAILED MEASUREMENT: %d %s %s in the render" % (len(found), kind, name))
        sys.exit(2)
    return found[0]


# ---- 1. mounts
def mounts(pod):
    """{(path, subPath): the Secret behind it} of the first container."""
    src = {v["name"]: (v.get("secret") or {}).get("secretName") for v in pod["volumes"]}
    return {(m["mountPath"].rstrip("/"), m.get("subPath")): src.get(m["name"]) for m in pod["containers"][0]["volumeMounts"]}


def missing_mounts(docs):
    api = mounts(one(docs, "Deployment", "keystone-api")["spec"]["template"]["spec"])
    job = mounts(one(docs, "CronJob", "keystone-credential-rotate")["spec"]["jobTemplate"]["spec"]["template"]["spec"])
    need = {k: v for k, v in api.items() if v == "keystone-fernet-keys" or k[0].startswith("/etc/mysql/certs")}
    if "keystone-fernet-keys" not in need.values():
        print("FAILED MEASUREMENT: the API pod mounts no Fernet keys, so there is nothing to compare with")
        sys.exit(2)
    return ["keystone-credential-rotate does not mount %s from %s" % (k[0], v) for k, v in need.items() if job.get(k) != v]


# ---- 2. behaviour
class Killed(Exception):
    pass


class World:
    """The cluster: one keys Secret, the credentials in the database, and API pods that see new keys only after a wait."""

    def __init__(self, source, kind="credential", data=None):
        self.source, self.kind, self.limit, self.count = source, kind, 3 if kind == "credential" else 7, 0
        self.exists, self.version, self.annotations = True, 1, {"helm.sh/resource-policy": "keep"}
        self.data = {"0": self.new(), "1": self.new()} if data is None else data
        self.pods, self.creds, self.calls, self.bad = dict(self.data), [], [], []
        self.fail_call = self.put_status = self.kill_sleep = self.overwrite = self.other_call = None
        self.fernet, self.writable = True, True
        self.clock, self.interval = 1800000000, "0"

    def new(self):
        self.count += 1
        return "key-%d" % self.count

    @staticmethod
    def top(keys):
        return keys[max((k for k in keys if k.isdigit()), key=int)]

    def write(self):
        """An API pod stores a credential with the key it has."""
        self.creds.append(self.top(self.pods))

    def look(self, when):
        for n, key in enumerate(self.creds):
            if key not in self.data.values():
                self.bad.append("%s: credential %d is encrypted with a key that is gone" % (when, n))

    # keystone-manage
    def manage(self, argv, **_):
        cmd, d = argv[1], self.dir
        self.calls.append(cmd)
        if self.fail_call == len(self.calls) or not self.fernet:
            return 1
        if self.other_call == len(self.calls):
            self.annotations.pop(MARK, None)
            self.version += 1
        disk = {f: open(d + f).read() for f in os.listdir(d) if f.isdigit()}
        if cmd == "credential_migrate":
            if any(c not in disk.values() for c in self.creds):
                return 1
            self.creds = [self.top(disk)] * len(self.creds)
            return 0
        if not self.writable:
            return 0
        if cmd.endswith("_setup"):
            disk = {"0": self.new(), "1": self.new()}
        else:
            if cmd == "credential_rotate" and any(c != self.top(disk) for c in self.creds):
                return 1
            disk[str(max(map(int, disk)) + 1)] = disk.pop("0")
            for old in sorted(disk, key=int)[:-(self.limit - 1)]:
                del disk[old]
            disk["0"] = self.new()
        for f in os.listdir(d):
            os.remove(d + f)
        for f, v in disk.items():
            open(d + f, "w").write(v)
        return 0

    # the Kubernetes API
    def answer(self, status, body=None):
        return types.SimpleNamespace(status_code=status, text="", json=lambda: body)

    def secret(self):
        import base64
        return {"metadata": {"name": "keystone-%s-keys" % self.kind, "resourceVersion": str(self.version), "annotations": dict(self.annotations)},
                "data": {k: base64.b64encode(v.encode()).decode() for k, v in self.data.items()}}

    def get(self, url, **_):
        return self.answer(200, self.secret()) if self.exists else self.answer(404)

    def post(self, url, json=None, **_):
        self.exists, self.data, self.annotations = True, {}, dict(json["metadata"]["annotations"])
        return self.answer(201)

    def put(self, url, json=None, **_):
        import base64
        if self.put_status:
            return self.answer(self.put_status)
        if json["metadata"]["resourceVersion"] != str(self.version):
            return self.answer(409)
        self.data = {k: base64.b64decode(v).decode() for k, v in json["data"].items()}
        self.annotations, self.version = dict(json["metadata"].get("annotations") or {}), self.version + 1
        self.look("after the Secret changed")
        return self.answer(200)

    def sleep(self, _seconds):
        self.clock += 1
        self.write()
        if self.kill_sleep:
            self.kill_sleep = None
            raise Killed()
        if self.overwrite is not None:
            self.data, self.overwrite, self.version = self.overwrite, None, self.version + 1
        self.pods = dict(self.data)

    def attempt(self):
        """One start of the container. Its key directory stays between attempts of one Job."""
        ns = {"__name__": "fernet_manage"}
        fakes = {"requests": types.SimpleNamespace(get=self.get, put=self.put, post=self.post)}
        env = {"KEYSTONE_KEYS_REPOSITORY": self.dir, "KEYSTONE_USER": pwd.getpwuid(os.getuid()).pw_name, "KEYSTONE_GROUP": "x",
               "KUBERNETES_NAMESPACE": "x", "KEYSTONE_CREDENTIAL_MIGRATE_WAIT": "1", "KEYSTONE_CREDENTIAL_MIN_INTERVAL": self.interval}
        old_mod, old_env, old_argv = sys.modules.get("requests"), dict(os.environ), sys.argv
        sys.modules.update(fakes)
        os.environ.update(env)
        sys.argv = ["fernet-manage.py", self.command]
        self.calls = []
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                exec(compile(self.source, "fernet-manage.py", "exec"), ns)
                ns["LOG"].disabled = True
                ns["read_kube_config"] = lambda: None
                ns["subprocess"] = types.SimpleNamespace(call=self.manage)
                ns["time"] = types.SimpleNamespace(sleep=self.sleep, time=lambda: self.clock)
                ns["main"]()
            return 0
        except SystemExit as e:
            return e.code or 0
        except Killed:
            return 137
        finally:
            sys.argv = old_argv
            os.environ.clear()
            os.environ.update(old_env)
            sys.modules.pop("requests")
            if old_mod:
                sys.modules["requests"] = old_mod

    @contextlib.contextmanager
    def job(self, command=None):
        self.command = command or self.kind + "_rotate"
        with tempfile.TemporaryDirectory() as d:
            self.dir = d + "/"
            yield self


def scenarios(source):
    """Every broken promise, as text. Empty is good."""
    out = []

    def expect(ok, what):
        if not ok:
            out.append(what)

    def done(w, name):
        w.look("at the end")
        expect(not w.bad, "%s: %s" % (name, w.bad[:1]))
        expect(set(w.creds) <= {w.top(w.data)}, "%s: a credential is not on the newest key" % name)
        expect(MARK not in w.annotations, "%s: the round is still marked as unfinished" % name)
        expect(w.annotations.get("helm.sh/resource-policy") == "keep", "%s: the Secret lost its annotations" % name)

    w = World(source)
    w.write()
    for n in range(1, 6):
        before = dict(w.data)
        with w.job():
            expect(w.attempt() == 0, "round %d fails" % n)
        expect(w.top(w.data) == before["0"] and w.data["0"] not in before.values(), "round %d: the keys did not rotate" % n)
        expect(len(w.data) == 3, "round %d: %d keys" % (n, len(w.data)))
        done(w, "round %d" % n)
        w.write()

    # a command fails: before the Secret is written nothing may change, after it the next attempt finishes the round
    for n in (1, 2, 3):
        w = World(source)
        w.write()
        before = dict(w.data)
        w.fail_call = n
        with w.job():
            expect(w.attempt() != 0, "command %d fails and the Job succeeds" % n)
            expect(n == 3 or w.data == before, "command %d fails and the Secret changed" % n)
            w.fail_call = None
            expect(w.attempt() == 0, "command %d failed: the next attempt fails too" % n)
        expect(max(map(int, w.data)) == 2, "command %d failed: the next attempt left key %s as the newest" % (n, max(w.data, key=int)))
        done(w, "after command %d failed" % n)

    w = World(source)
    before, w.put_status = dict(w.data), 500
    with w.job():
        expect(w.attempt() != 0 and w.data == before, "the API refuses the new keys and the Job succeeds")
        w.put_status = None
        expect(w.attempt() == 0, "the API refused once: the next attempt fails too")
    expect(max(map(int, w.data)) == 2, "the API refused once: the next attempt used the keys the first one left on disk")
    done(w, "after the API refused")

    for what in ("fernet", "writable"):
        w = World(source)
        before = dict(w.data)
        setattr(w, what, False)
        with w.job():
            expect(w.attempt() != 0, "%s: nothing rotated and the Job succeeds" % {"fernet": "no Fernet keys", "writable": "a key directory it cannot write"}[what])
        expect(w.data == before, "%s: the Secret changed" % what)

    # the pod dies while it waits, and the API pods still write with the old key
    w = World(source)
    w.write()
    w.kill_sleep = True
    with w.job():
        expect(w.attempt() == 137, "the pod was not killed during the wait")
    with w.job():
        expect(w.attempt() == 0, "killed during the wait: the next Job fails")
    expect(max(map(int, w.data)) == 2, "killed during the wait: the next Job rotated a second time")
    done(w, "killed during the wait")

    # a credential from a pod that got its keys late
    w = World(source)
    with w.job():
        w.attempt()
    w.creds.append(w.data["1"])
    with w.job():
        expect(w.attempt() == 0, "a credential left on an older key blocks every later rotation")
    done(w, "a credential left on an older key")

    # a chart render that read the Secret before the rotation puts the old keys back
    w = World(source)
    w.write()
    w.overwrite = dict(w.data)
    with w.job():
        expect(w.attempt() != 0, "the old keys came back and the Job succeeds")
        w.look("the old keys came back")
        expect(w.attempt() == 0, "the old keys came back: the next attempt fails too")
    done(w, "the old keys came back")

    # a second run finishes the same round first
    w = World(source)
    w.write()
    w.other_call = 3
    with w.job():
        expect(w.attempt() == 0, "another run finished the round first and the Job fails")
    expect(max(map(int, w.data)) == 2, "two runs at once rotated twice")
    done(w, "two runs at once")

    # a second rotation soon after a finished one, and one an hour later; an unfinished round is finished at any time
    w = World(source)
    w.write()
    w.interval = "3600"
    with w.job():
        expect(w.attempt() == 0, "the first rotation fails with an interval set")
    before = dict(w.data)
    w.clock += 3000
    with w.job():
        expect(w.attempt() != 0 and w.data == before, "a second rotation soon after the first is not refused")
    w.clock += 601
    w.kill_sleep = True
    with w.job():
        expect(w.attempt() == 137 and w.data != before, "a rotation an hour after the last one is refused")
    with w.job():
        expect(w.attempt() == 0, "an unfinished round is refused because of the interval")
    expect(max(map(int, w.data)) == 3, "with an interval set: key %s is the newest after two rotations" % max(w.data, key=int))
    done(w, "with an interval set")
    w = World(source)
    w.write()
    w.interval, w.overwrite = "3600", dict(w.data)
    with w.job():
        expect(w.attempt() != 0, "the old keys came back and the Job succeeds")
        expect(w.attempt() == 0, "a rotation that was undone counts as finished")
    done(w, "with an interval set, after the old keys came back")

    # a clock that was wrong once: a time in the future blocks nothing
    w = World(source)
    w.write()
    w.interval = "3600"
    w.annotations["openstack.krateo.io/credential-rotated-at"] = str(w.clock + 86400)
    with w.job():
        expect(w.attempt() == 0 and max(map(int, w.data)) == 2, "a time in the future blocks the rotation")
    done(w, "with a time in the future")

    # something that is no key in the Secret
    w = World(source, data={"0": "a", "1": "b", "note": "c"})
    with w.job():
        expect(w.attempt() == 0 and w.top({k: v for k, v in w.data.items() if k.isdigit()}) == "a", "an entry that is no key stops the rotation")

    # the token keys, and setup
    w = World(source, "fernet")
    before = dict(w.data)
    w.fail_call = 1
    with w.job():
        expect(w.attempt() != 0 and w.data == before, "fernet_rotate fails and the Job succeeds, or the Secret changed")
        w.fail_call = None
        expect(w.attempt() == 0 and w.top(w.data) == before["0"], "fernet_rotate does not rotate")
    for kind in ("fernet", "credential"):
        w = World(source, kind, {})
        w.exists, w.fail_call = False, 1
        with w.job(kind + "_setup"):
            expect(w.attempt() != 0 and not w.data, "%s_setup fails and the Job succeeds" % kind)
            w.fail_call = None
            expect(w.attempt() == 0 and len(w.data) == 2, "%s_setup makes no keys" % kind)
            keys = dict(w.data)
            expect(w.attempt() == 0 and w.data == keys, "%s_setup changes keys that exist" % kind)
    return out


# ---- 3. planted faults: (what, text in the rendered script, replacement)
PLANTED = [
    ("a failed command is ignored", "    if code != 0:\n", "    if False:\n"),
    ("a rotation without a new key passes", "    if primary_key(data) <= primary_key(secret['data']):\n", "    if False:\n"),
    ("keys of a failed attempt stay on disk", "            os.remove(FERNET_DIR + name)\n", "            pass\n"),
    ("an unfinished round is not finished first", "    if MIGRATE_PENDING in annotations:\n", "    if False:\n"),
    ("no migration before the rotation", "        execute_command('credential_migrate')\n        secret['data']", "        secret['data']"),
    ("no migration after the rotation", "    execute_command('credential_migrate')\n    annotations = secret", "    annotations = secret"),
    ("no wait for the API pods", "    time.sleep(migrate_wait)\n", ""),
    ("the keys are not read again after the wait", "    write_to_files(secret['data'])\n    execute_command('credential_migrate')\n    annotations = secret",
     "    execute_command('credential_migrate')\n    annotations = secret"),
    ("keys that are not the new ones pass", "    if expected is not None and secret['data'] != expected:\n", "    if False:\n"),
    ("a second rotation right after the first is allowed", "0 <= time.time() - int(rotated_at) < interval", "False"),
    ("a time in the future blocks the rotation", "0 <= time.time() - int(rotated_at) < interval", "time.time() - int(rotated_at) < interval"),
    ("an undone rotation counts as finished", "    if expected is None or secret['data'] == expected:\n", "    if True:\n"),
    ("a round another run finished is a failure", "        if not now or MIGRATE_PENDING in (now['metadata'].get('annotations') or {}):\n", "        if True:\n"),
]

findings = []
defaults = render()
for d in defaults:
    if d["kind"] == "CronJob" and d["metadata"]["name"] in ("keystone-credential-rotate", "keystone-fernet-rotate"):
        findings.append("%s is on by default" % d["metadata"]["name"])
on = render(*ON)
if one(on, "CronJob", "keystone-credential-rotate")["spec"]["jobTemplate"]["spec"]["template"]["spec"]["restartPolicy"] != "Never":
    findings.append("keystone-credential-rotate does not keep the pod, and the log, of a failed attempt")
for label, docs in (("", on), (" with tls.oslo_db", render(*ON, *TLS))):
    findings += [m + label for m in missing_mounts(docs)]
if not any(p.startswith("/etc/mysql/certs") for p, _ in mounts(one(docs, "Deployment", "keystone-api")["spec"]["template"]["spec"])):
    print("FAILED MEASUREMENT: tls.oslo_db mounts no certificates in the API pod, so there is nothing to compare with")
    sys.exit(2)


def wrong_rights(docs):
    """What the rotation accounts may do with Secrets, apart from get and update on their own one."""
    out = []
    for kind in ("credential", "fernet"):
        rules = [r for r in one(docs, "Role", "keystone-%s-rotate" % kind)["rules"] if "secrets" in r["resources"]]
        if [(r.get("resourceNames"), sorted(r["verbs"])) for r in rules] != [(["keystone-%s-keys" % kind], ["get", "update"])]:
            out.append("keystone-%s-rotate may do more with Secrets, or less, than get and update its own: %s" % (kind, rules))
    return out


findings += wrong_rights(on)
planted = copy.deepcopy(on)
one(planted, "Role", "keystone-credential-rotate")["rules"][0].pop("resourceNames")
if not wrong_rights(planted):
    print("FAILED MEASUREMENT: self-test: a rotation account with rights on every Secret passes")
    sys.exit(2)
planted = copy.deepcopy(on)
pod = one(planted, "CronJob", "keystone-credential-rotate")["spec"]["jobTemplate"]["spec"]["template"]["spec"]
pod["containers"][0]["volumeMounts"] = [m for m in pod["containers"][0]["volumeMounts"] if m["name"] != "keystone-fernet-keys"]
if not missing_mounts(planted):
    print("FAILED MEASUREMENT: self-test: a CronJob without the Fernet keys passes")
    sys.exit(2)

script = one(on, "ConfigMap", "keystone-bin")["data"]["fernet-manage.py"]


def wrong_times(docs, text, wait, interval):
    """The two times from the values, under the names the script reads."""
    c = one(docs, "CronJob", "keystone-credential-rotate")["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    env = {e["name"]: e.get("value") for e in c["env"]}
    return ["the script reads %s %d times and the CronJob sets it to %r, not %r" % (n, text.count("os.getenv('%s'" % n), env.get(n), v)
            for n, v in (("KEYSTONE_CREDENTIAL_MIGRATE_WAIT", wait), ("KEYSTONE_CREDENTIAL_MIN_INTERVAL", interval))
            if env.get(n) != v or text.count("os.getenv('%s'" % n) != 1]


WAIT, EVERY = "jobs.credential_rotate.migrate_wait", "jobs.credential_rotate.min_interval"
findings += wrong_times(on, script, "120", "3600")
for args, want in ((["--set", WAIT + "=0", "--set", EVERY + "=0"], ("0", "0")), (["--set-string", WAIT + "=90", "--set-string", EVERY + "=7200"], ("90", "7200")),
                   (["--set-json", WAIT + "=2000000", "--set-json", EVERY + "=2592000"], ("2000000", "2592000"))):
    findings += wrong_times(render(*ON, *args), script, *want)
for name in (WAIT, EVERY):
    for how, value in (("--set-string", "1h"), ("--set-string", ""), ("--set-string", "0300"), ("--set-json", "null"), ("--set-json", "-1"), ("--set-json", "1.5"),
                       ("--set-json", "true"), ("--set-json", "[60]")):
        r = template(*ON, how, "%s=%s" % (name, value))
        if r.returncode == 0 or "%s is " % name not in r.stderr:
            findings.append("%s=%s is not refused: %s" % (name, value, r.stderr[-200:] or "it renders"))
planted = copy.deepcopy(on)
for e in one(planted, "CronJob", "keystone-credential-rotate")["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]:
    e["name"] = e["name"].replace("MIN_INTERVAL", "INTERVAL")
if not wrong_times(planted, script, "120", "3600"):
    print("FAILED MEASUREMENT: self-test: a CronJob that gives the interval another name passes")
    sys.exit(2)
findings += scenarios(script)
for f in findings:
    print("FAIL: " + f)
if findings:
    sys.exit(1)
for what, old, new in PLANTED:
    if script.count(old) != 1:
        print("FAILED MEASUREMENT: self-test '%s': the text to change is there %d times" % (what, script.count(old)))
        sys.exit(2)
    caught = scenarios(script.replace(old, new))
    if not caught:
        print("FAILED MEASUREMENT: self-test: nothing notices it when %s" % what)
        sys.exit(2)
    print("planted: %-45s -> %s" % (what, caught[0]))

print("OK: the key rotation CronJobs have what they need; 5 rounds and %d kinds of failure lose no credential; %d planted faults caught"
      % (13, len(PLANTED) + 3))
