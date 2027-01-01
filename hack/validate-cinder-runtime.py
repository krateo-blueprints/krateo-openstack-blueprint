#!/usr/bin/env python3
"""cinder-api is restarted when it is stuck, not when it is busy, and Cinder's root helper passes the image's filter.

    hack/validate-cinder-runtime.py [repo-root] [--self-test]

  1. The rendered liveness script is RUN against a small stand-in for uwsgi: every thread busy is alive while requests still
     end or a worker has just started, and not when none has ended for the limit; a free thread must answer.
  2. The limit is three times the RPC timeout, also when conf.cinder.DEFAULT.rpc_response_timeout is changed; what the script
     cannot read (stats as a socket file, stats-http off, `cheaper`) is refused with the name of the field.
  3. helper_command of both privsep contexts, completed as oslo.privsep does it, matches FILTERS. Those two lines are copied
     from etc/cinder/rootwrap.d/volume.filters of Cinder 2026.2; the image carries that file, and this gate cannot see it.
  4. Two pods of cinder-volume, cinder-backup or manila-share are refused, by the form and by the chart itself, because all have one host name.

--self-test plants a fault in a copy of the chart, one at a time, and requires a finding for each.
"""
import base64
import configparser
import http.server
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
ROOT = os.path.abspath(ARGS[0] if ARGS else ".")
spec = importlib.util.spec_from_file_location("gate_values", os.path.join(ROOT, "hack", "gate_values.py"))
gate_values = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate_values)

LINE = r"privsep-helper, --config-file, /etc/(?!\.\.).*, --privsep_context, %s, --privsep_sock_path, /tmp/.*"
FILTERS = {"cinder_sys_admin": ("cinder.privsep.sys_admin_pctxt", LINE % "cinder.privsep.sys_admin_pctxt"),
           "privsep_osbrick": ("os_brick.privileged.default", LINE % "os_brick.privileged.default")}
ROOTWRAP = ["sudo", "cinder-rootwrap", "/etc/cinder/rootwrap.conf"]


def render(chart, values=""):
    """(docs, error)"""
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
        f.write(values)
        f.flush()
        r = subprocess.run(["helm", "template", "gate", chart, "--kube-version", "1.36.0", *gate_values.helm_args(chart), "-f", f.name],
                           capture_output=True, text=True)
    if r.returncode:
        return None, r.stderr.strip()[-900:]
    return [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)], None


def read(docs):
    """(cinder.conf, liveness command, its timeout, liveness script)"""
    conf, command, timeout, script = None, [], 0, None
    for d in docs:
        data = d.get("data") or {}
        if d.get("kind") == "Secret" and "cinder.conf" in data:
            conf = configparser.RawConfigParser(strict=False)
            conf.read_string(base64.b64decode(data["cinder.conf"]).decode())
        if d.get("kind") == "ConfigMap" and "cinder-live.py" in data:
            script = data["cinder-live.py"]
        if d.get("kind") == "Deployment" and d["metadata"]["name"] == "cinder-api":
            for c in d["spec"]["template"]["spec"]["containers"]:
                if c["name"] == "cinder-api":
                    probe = c.get("livenessProbe") or {}
                    command, timeout = (probe.get("exec") or {}).get("command") or [], probe.get("timeoutSeconds") or 0
    return conf, command, timeout, script


def judge_helper(conf):
    bad = []
    for section, (context, line) in FILTERS.items():
        cmd = shlex.split(conf.get(section, "helper_command", fallback=""))
        args = cmd[3:] + ["--privsep_context", context, "--privsep_sock_path", "/tmp/tmpabc/privsep.sock"]
        want = [p.strip() for p in line.split(", ")]
        if cmd[:3] != ROOTWRAP or len(args) != len(want) or not all(re.match(p + "$", a) for p, a in zip(want, args)):
            bad.append("[%s] helper_command %r does not pass the image's rootwrap filter" % (section, " ".join(cmd)))
    return bad


class FakeUwsgi:
    """uwsgi's two sockets. looks: what the stats say at each look, as (busy flag per thread, requests, last_spawn)."""

    def __init__(self, looks, answers, stats=True):
        docs = [b'{"workers":[{"id":1,"requests":%d,"delta_requests":7,"last_spawn":%d,"cores":[%s]}]}' % (n, spawn, b",".join(
            b'{"id":%d,"requests":%d,"in_request":%d}' % (i, n, b) for i, b in enumerate(busy))) for busy, n, spawn in looks]

        def handler(bodies, wait):
            class H(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    body = bodies.pop(0) if len(bodies) > 1 else bodies[0]
                    time.sleep(wait)
                    try:
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(body)
                    except OSError:
                        pass  # the probe stopped waiting

                def log_message(self, *a):
                    pass
            return H
        self.servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), h) for h in (handler([b"OK"], 0 if answers else 8), handler(docs, 0))]
        for s in self.servers:
            s.daemon_threads = True
        self.health, self.stats = ["127.0.0.1:%d" % s.server_address[1] for s in self.servers]
        for s in self.servers[:2 if stats else 1]:
            threading.Thread(target=s.serve_forever, daemon=True).start()
        if not stats:
            self.servers[1].server_close()

    def close(self):
        for s in self.servers:
            threading.Thread(target=s.shutdown, daemon=True).start()


BUSY, FREE = [1, 1], [1, 0]
# name, looks, /healthcheck answers, stats answer, runs (2 s apart, with a limit of 1 s), alive at the last run
CASES = [
    ("idle", [([0, 0], 5, 1)], True, True, 1, True),
    ("every thread busy, seen for the first time", [(BUSY, 5, 1)], False, True, 1, True),
    ("every thread busy and a request has ended", [(BUSY, 5, 1), (BUSY, 6, 1)], False, True, 2, True),
    ("every thread busy and none has ended", [(BUSY, 5, 1)], False, True, 2, False),
    ("every thread busy, the worker is a new one", [(BUSY, 5, 1), (BUSY, 5, 2)], False, True, 2, True),
    ("a thread is free and nothing answers", [(FREE, 5, 1)], False, True, 1, False),
    ("free at the first look, busy at the second", [(FREE, 5, 1), (BUSY, 5, 1)], False, True, 1, True),
    ("uwsgi's master does not answer", [([0, 0], 5, 1)], True, False, 1, False),
]


def judge_probe(command, timeout, script):
    if script is None or command[:2] != ["python3", "/tmp/cinder-live.py"] or len(command) != 5:
        return ["cinder-api's liveness is not cinder-live.py with uwsgi's stats and a limit: %s" % command]
    bad = []
    if command[3] != "127.0.0.1:1717" or command[4] != "180":
        bad.append("the liveness command ends in %s, want 127.0.0.1:1717 and 180, three times the RPC timeout" % command[3:])
    if int(timeout) < 13:
        bad.append("liveness timeoutSeconds is %s, want at least 13: the script may need 12 s" % timeout)
    for name, looks, answers, stats, runs, alive in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            path, state = os.path.join(tmp, "live.py"), "/tmp/cinder-live.state"
            if script.count(state) != 1:
                return bad + ["the liveness script names %s %d times, want once" % (state, script.count(state))]
            with open(path, "w") as f:
                f.write(script.replace(state, os.path.join(tmp, "state")))
            u = FakeUwsgi(looks, answers, stats)
            for i in range(runs):
                time.sleep(2 if i else 0)
                r = subprocess.run([sys.executable, "-I", path, "http://%s/healthcheck" % u.health, u.stats, "1"], capture_output=True, text=True, timeout=30)
            u.close()
            if (r.returncode == 0) != alive:
                bad.append("liveness, %s: exit %d, want %s: %s" % (name, r.returncode, "0" if alive else "a failure", (r.stdout + r.stderr).strip()[-200:]))
    return bad


def judge_overrides(chart):
    bad = []
    docs, err = render(chart, "conf:\n  cinder:\n    DEFAULT:\n      rpc_response_timeout: 120\n")
    if not docs or read(docs)[1][-1:] != ["360"]:
        bad.append("rpc_response_timeout: 120 does not make the limit 360: %s" % (err or read(docs)[1]))
    for line, field in (("stats: /tmp/stats.sock", "stats"), ("stats: null", "stats"), ("stats-http: false", "stats-http"), ("cheaper: 1", "cheaper")):
        docs, err = render(chart, "conf:\n  cinder_api_uwsgi:\n    uwsgi:\n      %s\n" % line)
        if docs or "conf.cinder_api_uwsgi.uwsgi.%s is " % field not in err:
            bad.append("%s is not refused with the name of the field: %s" % (line, err))
    return bad


def judge_replicas(chart, key):
    """The form refuses 2, and so does the chart when the form is not asked."""
    bad = []
    two = "pod:\n  replicas:\n    %s: 2\n" % key
    docs, err = render(chart, two)
    if docs or "maximum" not in err and "less than or equal to 1" not in err:
        bad.append("the schema does not refuse pod.replicas.%s: 2: %s" % (key, err))
    schema = os.path.join(chart, "values.schema.json")
    os.rename(schema, schema + ".off")
    try:
        docs, err = render(chart, two)
        one, err1 = render(chart)
    finally:
        os.rename(schema + ".off", schema)
    if docs or "pod.replicas.%s is 2" % key not in err:
        bad.append("the chart does not refuse pod.replicas.%s: 2: %s" % (key, err))
    if not one:
        bad.append("one pod does not render either: %s" % err1)
    return bad


def judge(chart):
    docs, err = render(chart)
    if not docs:
        return ["the cinder chart does not render: %s" % err]
    conf, command, timeout, script = read(docs)
    if conf is None:
        return ["no cinder.conf in the render, so nothing was checked"]
    return judge_helper(conf) + judge_probe(command, timeout, script) + judge_overrides(chart) + \
        judge_replicas(chart, "volume") + judge_replicas(chart, "backup")


def copy_chart(dst, name="cinder"):
    shutil.copytree(os.path.join(ROOT, "blueprints", name, "chart"), dst)
    shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(dst, "charts", "helm-toolkit"), dirs_exist_ok=True)
    path = os.path.join(dst, "Chart.yaml")
    with open(path) as f:
        text = f.read()
    with open(path, "w") as f:
        f.write(text.replace("CHART_VERSION", "0.0.0-gate"))


VALUES, DEPLOY, LIVE = "values.yaml", "templates/deployment-api.yaml", "templates/bin/_cinder-live.py.tpl"
COMMAND = "      helper_command: sudo cinder-rootwrap /etc/cinder/rootwrap.conf privsep-helper --config-file /etc/cinder/cinder.conf\n"
BACKUP = 'the other is working on.",\n              "minimum": 1,\n              '
SCHEMA = 'change the same volumes at the same time.",\n              "minimum": 1,\n              '
# name, file, text, its replacement, words of the finding
FAULTS = [
    ("no helper_command for Cinder", VALUES, "    cinder_sys_admin:\n" + COMMAND, "", "[cinder_sys_admin]"),
    ("one argument more for os-brick", VALUES, "    privsep_osbrick:\n" + COMMAND,
     "    privsep_osbrick:\n" + COMMAND.rstrip("\n") + " --config-dir /etc/cinder/cinder.conf.d\n", "[privsep_osbrick]"),
    ("busy is always alive", LIVE, "if waited > float(limit):", "if False:", "none has ended"),
    ("busy is never alive", LIVE, "if waited > float(limit):", "if True:", "first time"),
    ("a new worker is not noticed", LIVE, "(?:requests|last_spawn)", "(?:requests)", "new one"),
    ("requests are not noticed", LIVE, "(?:requests|last_spawn)", "(?:last_spawn)", "a request has ended"),
    ("one look only", LIVE, "for _ in range(2):", "for _ in range(1):", "busy at the second"),
    ("a fixed limit", DEPLOY, "mul 3 (.Values.conf.cinder.DEFAULT.rpc_response_timeout | default 60 | int)", "print 180", "does not make the limit 360"),
    ("cheaper is not checked", DEPLOY, 'if not (has (index $uwsgi "cheaper" | default "0" | toString) (list "0" "false"))', "if false", "cheaper: 1"),
    ("the chart allows two cinder-volume", "templates/validate.yaml", "if gt (int64 .Values.pod.replicas.volume) 1", "if false", "the chart does not refuse"),
    ("the form allows two cinder-volume", "values.schema.json", SCHEMA + '"maximum": 1', SCHEMA + '"maximum": 5', "the schema does not refuse"),
    ("the chart allows two cinder-backup", "templates/validate.yaml", "if gt (int64 .Values.pod.replicas.backup) 1", "if false", "the chart does not refuse"),
    ("the form allows two cinder-backup", "values.schema.json", BACKUP + '"maximum": 1', BACKUP + '"maximum": 5', "the schema does not refuse"),
]


def self_test():
    wrong = 0
    for name, file, old, new, words in FAULTS:
        with tempfile.TemporaryDirectory() as tmp:
            chart = os.path.join(tmp, "chart")
            copy_chart(chart)
            path = os.path.join(chart, file)
            with open(path) as f:
                text = f.read()
            if text.count(old) != 1:
                print("SELF-TEST FAIL: %s: %r is in %s %d times, want once" % (name, old, file, text.count(old)))
                wrong += 1
                continue
            with open(path, "w") as f:
                f.write(text.replace(old, new))
            found = judge(chart)
        if not any(words in x for x in found):
            print("SELF-TEST FAIL: %s: no finding with %r in %s" % (name, words, found))
            wrong += 1
    print("self-test: %d planted fault(s), %d not found" % (len(FAULTS), wrong))
    return 1 if wrong else 0


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    if "--self-test" in sys.argv:
        return self_test()
    with tempfile.TemporaryDirectory() as tmp:
        chart = os.path.join(tmp, "chart")
        copy_chart(chart)
        bad = judge(chart)
        manila = os.path.join(tmp, "manila")
        copy_chart(manila, "manila")
        bad += judge_replicas(manila, "share")
    for b in bad:
        print("FAIL: " + b)
    if not bad:
        print("OK: cinder-api's liveness passed %d cases, and both helper commands pass the filter; a second cinder-volume, cinder-backup or manila-share is refused" % len(CASES))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
