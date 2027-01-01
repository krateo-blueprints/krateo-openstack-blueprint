#!/usr/bin/env python3
"""glance-api takes uploads side by side and is restarted when it is dead, not when it is busy.

    hack/validate-glance-uploads.py [repo-root] [--self-test]

Measured on 0.3.89 (one uwsgi process, one thread): one upload at 100 KiB/s blocked every other request, the liveness probe
got no answer, and the kubelet killed the container after 33 s with the upload in it. A chunk of exactly 1 MiB, which
python-glanceclient sends, was refused with a 500.

  1. The rendered uwsgi ini has room for several uploads (processes x threads, at least MIN_THREADS), takes chunks larger
     than 1 MiB, and keeps its stats on the loopback address.
  2. What a user sets arrives there: a number from a values file as a whole number, never 4.194304e+06; null removes the
     line; the probe follows a stats port that is moved, and what it cannot read is refused with a message
     that names the field: an address that is not a port, stats-http off, uwsgi's `cheaper`.
  3. The rendered liveness script is RUN against a small stand-in for uwsgi (stats and /healthcheck): every thread busy is
     alive, at the second look too; a free thread that does not answer, an error answer, a master that does not answer and
     an app that is not loaded are not.

--self-test plants a fault in a copy of the chart, one at a time, and requires a finding for each.
"""
import base64
import configparser
import http.server
import json
import os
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
MIN_THREADS = 4
MIB = 1048576


def render(chart, values=None):
    """(docs, error) of the chart directory, which already holds helm-toolkit."""
    cmd = ["helm", "template", "gate", chart, "--kube-version", "1.36.0"]
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
        if values is not None:
            f.write(values)
            f.flush()
            cmd += ["-f", f.name]
        r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        return None, r.stderr.strip()[-900:]
    return [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)], None


def read(docs):
    """(uwsgi options, liveness probe, liveness script)"""
    ini, probe, script = {}, {}, None
    for d in docs:
        data = d.get("data") or {}
        if d.get("kind") == "Secret" and "glance-api-uwsgi.ini" in data:
            p = configparser.RawConfigParser(strict=False)
            p.read_string(base64.b64decode(data["glance-api-uwsgi.ini"]).decode())
            ini = dict(p.items("uwsgi"))
        if d.get("kind") == "ConfigMap" and "glance-live.py" in data:
            script = data["glance-live.py"]
        if d.get("kind") == "Deployment" and d["metadata"]["name"] == "glance-api":
            for c in d["spec"]["template"]["spec"]["containers"]:
                if c["name"] == "glance-api":
                    probe = c.get("livenessProbe") or {}
    return ini, probe, script


def number(v):
    return int(v) if v and v.isdigit() else 0


def judge_ini(ini):
    bad = []
    n = number(ini.get("processes")) * number(ini.get("threads", "1"))
    if n < MIN_THREADS:
        bad.append("uwsgi serves %d request(s) at a time, want at least %d: an upload holds one to its last byte" % (n, MIN_THREADS))
    if number(ini.get("chunked-input-limit")) < 2 * MIB:
        bad.append("chunked-input-limit is %r, want a whole number of at least %d: clients send chunks of 1 MiB and uwsgi counts the line end" % (
            ini.get("chunked-input-limit"), 2 * MIB))
    if not ini.get("stats", "").startswith("127.0.0.1:"):
        bad.append("uwsgi's stats listen on %r, want 127.0.0.1:<port>: only the container reads them" % ini.get("stats"))
    return bad


class FakeUwsgi:
    """uwsgi's two sockets: the master's stats and the workers' HTTP. busy: one flag per thread; later: the same from the second look on."""

    def __init__(self, busy, answer, text=b"", stats=True, later=None):
        docs = [b'{"workers":[{"id":1,"cores":[%s]}]}' % b",".join(
            b'{"id":%d,"in_request":%d,"text":"%s"}' % (i, b, text) for i, b in enumerate(flags)) for flags in (busy, later or busy)]

        def handler(status, bodies, wait):
            class H(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    body = bodies.pop(0) if len(bodies) > 1 else bodies[0]
                    time.sleep(wait)
                    try:
                        self.send_response(status)
                        self.end_headers()
                        self.wfile.write(body)
                    except OSError:
                        pass  # the probe stopped waiting

                def log_message(self, *a):
                    pass
            return H
        self.servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), h) for h in (
            handler(answer or 200, [b"OK"], 0 if answer else 8), handler(200, docs, 0))]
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


# name, threads busy, status of /healthcheck (None: no answer), other text in the document, stats answer, alive, threads busy at the second look
CASES = [
    ("idle", [0, 0], 200, b"", True, True),
    ("every thread busy, /healthcheck waits", [1, 1], None, b"", True, True),
    ("one thread free and it answers", [1, 0], 200, b"", True, True),
    ("a thread is free and nothing answers", [1, 0], None, b"", True, False),
    ("the application answers 500", [0, 0], 500, b"", True, False),
    ("uwsgi's master does not answer", [0, 0], 200, b"", False, False),
    ("no worker", [], 200, b"", True, False),
    ("busy, with other text that is not UTF-8 and imitates the key", [1, 1], None, rb'\"in_request\":0 ' + b"\xff\xfe", True, True),
    ("free at the first look, every thread busy at the second", [1, 0], None, b"", True, True, [1, 1]),
]


def judge_probe(probe, script):
    cmd = (probe.get("exec") or {}).get("command") or []
    if script is None or cmd[:2] != ["python3", "/tmp/glance-live.py"] or len(cmd) != 4:
        return ["glance-api's liveness is not glance-live.py with uwsgi's stats: %s" % json.dumps(probe)[:200]]
    bad = []
    if number(str(probe.get("timeoutSeconds"))) < 8:
        bad.append("liveness timeoutSeconds is %r, want at least 8: the script may need 7 s" % probe.get("timeoutSeconds"))
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "glance-live.py")
        with open(path, "w") as f:
            f.write(script)
        for name, busy, answer, text, stats, alive, *later in CASES:
            u = FakeUwsgi(busy, answer, text, stats, *later)
            r = subprocess.run([sys.executable, "-I", path, "http://%s/healthcheck" % u.health, u.stats], capture_output=True, text=True, timeout=30)
            u.close()
            if (r.returncode == 0) != alive:
                bad.append("liveness, %s: exit %d, want %s: %s" % (name, r.returncode, "0" if alive else "a failure", (r.stdout + r.stderr).strip()[-200:]))
    return bad


UWSGI = "conf:\n  glance_api_uwsgi:\n    uwsgi:\n      %s\n"


def judge_overrides(chart):
    """what a user sets reaches uwsgi"""
    bad = []

    def ask(line):
        docs, err = render(chart, UWSGI % line)
        return read(docs) if docs else (None, None, err)
    for line, key, want in (("chunked-input-limit: 8388608", "chunked-input-limit", "8388608"), ("threads: 5", "threads", "5"),
                            ("processes: 3", "processes", "3"), ("threads: null", "threads", None), ("listen: 1024", "listen", "1024")):
        ini, _, err = ask(line)
        if ini is None:
            bad.append("%s does not render: %s" % (line, err))
        elif ini.get(key) != want:
            bad.append("%s reaches uwsgi as %r, want %r" % (line, ini.get(key), want))
    docs, err = render(chart, "conf:\n  glance:\n    DEFAULT:\n      workers: 3\n")
    if not docs or read(docs)[0].get("processes") != "3":
        bad.append("conf.glance.DEFAULT.workers: 3 does not reach uwsgi's processes: %s" % (err or read(docs)[0].get("processes")))
    for line, last in (("stats: 0.0.0.0:1800", "127.0.0.1:1800"), ("stats: null", "http://127.0.0.1:9292/healthcheck")):
        ini, probe, err = ask(line)
        got = ((probe or {}).get("exec") or {}).get("command") or [err]
        if got[-1] != last:
            bad.append("with %s the liveness command ends in %r, want %r" % (line, got[-1], last))
    for line, field in (("stats: /tmp/stats.sock", "stats"), ("stats-http: false", "stats-http"), ("stats-http: null", "stats-http"), ("cheaper: 1", "cheaper")):
        ini, _, err = ask(line)
        if ini is not None:
            bad.append("%s renders, although the liveness probe cannot work with it" % line)
        elif "conf.glance_api_uwsgi.uwsgi.%s is " % field not in err:
            bad.append("%s is refused without naming the field: %s" % (line, err))
    for line in ("cheaper: 0", "stats: null\n      stats-http: false", "stats: null\n      cheaper: 1"):
        ini, _, err = ask(line)
        if ini is None:
            bad.append("%r does not render, although the liveness probe does not mind: %s" % (line, err))
    return bad


def copy_chart(dst):
    shutil.copytree(os.path.join(ROOT, "blueprints", "glance", "chart"), dst)
    shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(dst, "charts", "helm-toolkit"), dirs_exist_ok=True)
    cy = os.path.join(dst, "Chart.yaml")
    with open(cy) as f:
        text = f.read()
    with open(cy, "w") as f:
        f.write(text.replace("CHART_VERSION", "0.0.0-gate"))


def judge(chart):
    docs, err = render(chart)
    if not docs:
        return ["the glance chart does not render: %s" % err]
    ini, probe, script = read(docs)
    if not ini:
        return ["no glance-api-uwsgi.ini in the render, so nothing was checked"]
    return judge_ini(ini) + judge_probe(probe, script) + judge_overrides(chart)


VALUES, DEPLOY, ETC, LIVE = "values.yaml", "templates/deployment-api.yaml", "templates/configmap-etc.yaml", "templates/bin/_glance-live.py.tpl"
# name, file, text, its replacement, words of the finding
FAULTS = [
    ("0.3.89: one thread", VALUES, "      threads: 16\n", "", "at a time"),
    ("0.3.89: uwsgi's own chunk limit", VALUES, "      chunked-input-limit: 4194304\n", "", "chunked-input-limit is"),
    ("a limit of exactly one client chunk", VALUES, "chunked-input-limit: 4194304", "chunked-input-limit: 1048576", "chunked-input-limit is"),
    ("stats on another address", VALUES, "stats: 127.0.0.1:1717", "stats: 0.0.0.0:1717", "stats listen"),
    ("numbers left as floats", ETC, 'if kindIs "float64" $value', "if false", "reaches uwsgi as"),
    ("the probe keeps port 1717", DEPLOY, '127.0.0.1:{{ regexFind "[0-9]+$" $stats }}', "127.0.0.1:1717", "liveness command ends"),
    ("0.3.89: /healthcheck alone", LIVE, "if stats and all_busy(stats):", "if False:", "every thread busy"),
    ("one look only", LIVE, "for _ in range(2):", "for _ in range(1):", "busy at the second"),
    ("stats-http is not checked", DEPLOY, 'if ne (index $uwsgi "stats-http" | toString) "true"', "if false", "stats-http: false renders"),
    ("cheaper is not checked", DEPLOY, 'if not (has (index $uwsgi "cheaper" | default "0" | toString) (list "0" "false"))', "if false", "cheaper: 1 renders"),
    ("upstream: the stats alone", LIVE, "if stats and all_busy(stats):", "if stats and all_busy(stats) in (True, False):", "nothing answers"),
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
    for b in bad:
        print("FAIL: " + b)
    if not bad:
        print("OK: glance-api serves uploads side by side, takes chunks above 1 MiB, and its liveness passed %d cases" % len(CASES))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
