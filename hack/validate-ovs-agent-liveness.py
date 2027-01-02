#!/usr/bin/env python3
"""A neutron-ovs-agent whose loop hangs after a restart of Open vSwitch is restarted; a healthy one is not.

    hack/validate-ovs-agent-liveness.py [repo-root]

On OpenStack 2026.1 the agent's loop can hang for good when Open vSwitch restarts. Measured on 0.3.89: all agents of a
5-node cluster hung, br-int had no flows, running machines lost their network, and the pods stayed Ready. The liveness
script therefore looks for the agent's marker flow (neutron's CANARY_TABLE) in Open vSwitch. The start script reads the
table's number from the neutron in the image. An agent that stood still itself hangs with its flows in place (measured
too), so the script also listens whether the agent still asks Open vSwitch anything.

  1. THE RENDER. The neutron chart is rendered at its defaults. The OVS agent's liveness probe runs the script, and
     periodSeconds x failureThreshold is at most 180 s, with failureThreshold at least 3.
  2. THE SCRIPT RUNS, as rendered, with stand-ins for ovs-ofctl, python and the readiness script:
     - the flow is there: passes, and keeps passing;
     - the flow is gone: fails, and says why;
     - the flow was never there since the agent's start (a busy node starts it slowly): passes for 10 minutes, then fails
       (measured: an agent younger than the probe's first check hung, and a check without an end never restarted it);
     - the loop's thread, the oldest that sleeps, has not moved and the agent asks Open vSwitch nothing: passes for 12
       minutes, then fails. Each of these passes: it moved once in between (a healthy loop waits up to 10 minutes for an
       RPC), the agent still asks (an ECHO is not asking), we could not listen, the thread was never seen sleeping;
     - the number of the table is not known: passes (a neutron without the constant must not be restarted for ever);
     - the number is another one: that table is asked;
     - Open vSwitch does not answer: passes (the agent is not at fault);
     - RabbitMQ or neutron-server away (upstream's check fails): the first two failures pass, the third fails, each
       600 s apart as before; a pass in between starts the count again; not before the agent is 120 s old;
     - upstream's check runs once in 10 minutes, not at every call;
     - upstream's check does not end (RabbitMQ away): given up after RPC_PROBE_TIMEOUT + 60 s, and never counted;
     - the agent's start script forgets the count of the process before it.
  3. MUTANTS. The same cases on scripts with one planted fault each. Each must be caught, or the cases prove nothing.

Fails when helm or PyYAML is missing, and when a part finds nothing to check.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
CHART = os.path.join(ROOT, "blueprints", "neutron", "chart")
TOOLKIT = os.path.join(ROOT, "charts", "helm-toolkit")
LIVENESS = "neutron-openvswitch-agent-liveness.sh"
START = "neutron-openvswitch-agent.sh"
if shutil.which("helm") is None:
    print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
    sys.exit(2)


def render(tmp):
    w = os.path.join(tmp, "neutron")
    shutil.copytree(CHART, w)
    cy = os.path.join(w, "Chart.yaml")
    txt = open(cy).read()
    open(cy, "w").write(txt.replace("CHART_VERSION", "0.0.0-gate"))
    os.makedirs(os.path.join(w, "charts"), exist_ok=True)
    shutil.copytree(TOOLKIT, os.path.join(w, "charts", "helm-toolkit"))
    r = subprocess.run(["helm", "template", "neutron-gate", w, "--namespace", "openstack"], capture_output=True, text=True)
    if r.returncode:
        print("FAIL: neutron does not render: %s" % r.stderr.strip()[-300:])
        sys.exit(1)
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def probe_problems(docs):
    """the rendered probe of every OVS agent DaemonSet"""
    out, seen = [], 0
    for d in docs:
        if d.get("kind") != "DaemonSet":
            continue
        for c in d["spec"]["template"]["spec"]["containers"]:
            if c["name"] != "neutron-ovs-agent":
                continue
            seen += 1
            p = c.get("livenessProbe") or {}
            if (p.get("exec") or {}).get("command") != ["/tmp/" + LIVENESS]:
                out.append("%s: the liveness probe does not run %s" % (d["metadata"]["name"], LIVENESS))
            period, times = p.get("periodSeconds", 10), p.get("failureThreshold", 3)
            if period * times > 180:
                out.append("%s: a hung agent is restarted only after %d s (periodSeconds %d x failureThreshold %d): at most 180"
                           % (d["metadata"]["name"], period * times, period, times))
            if times < 3:
                out.append("%s: failureThreshold %d: one or two slow moments would restart a healthy agent"
                           % (d["metadata"]["name"], times))
    if not seen:
        out.append("no DaemonSet renders a neutron-ovs-agent container, so no probe was checked")
    return out


# as Open vSwitch prints them (ovs-ofctl snoop); the loop asks for the marker flow, another thread answers the ECHO
ECHO = ("OFPT_ECHO_REQUEST (OF1.3) (xid=0x0): 0 bytes of payload\nOFPT_ECHO_REPLY (OF1.3) (xid=0x0): 0 bytes of payload\n"
        "OFPT_PORT_STATUS (OF1.3) (xid=0x0): MOD: 7(tap0): addr:fe:16:3e:00:00:01\n")
ASKS = ECHO + "OFPST_FLOW request (OF1.3) (xid=0x7f1c): table=23\nOFPST_FLOW reply (OF1.3) (xid=0x7f1c):\n"
WRITES = "OFPT_FLOW_MOD (OF1.3) (xid=0x7f1d): ADD table:60 priority=3 actions=NORMAL\n"


class Pod:
    """the script's world: /tmp, and the programs it calls. Its agent is 120 s old, unless told otherwise"""

    def __init__(self, tmp, script, start, number="23", age=120):
        self.dir = tempfile.mkdtemp(dir=tmp)
        self.bin = os.path.join(self.dir, "bin")
        os.mkdir(self.bin)
        self.stub("ovs-ofctl", 'if [[ "$*" == *" snoop br-int" ]]; then cat "%s/talk" >&2 || exit 1; exit 124; fi\n'
                               'echo "$*" >> "%s/asked"\ncat "%s/flows" 2>/dev/null || { echo "br-int is not a bridge" >&2; exit 1; }\n'
                  % (self.dir, self.dir, self.dir))
        # the real one ends ovs-ofctl snoop with 124; here the stand-in ends so by itself
        self.stub("timeout", 'echo "$1" >> "%s/limits"\nshift\nexec "$@"\n' % self.dir)
        self.put("talk", ASKS)
        # python is the start script's question for the table's number, and upstream's check
        self.stub("python", 'if [ "$1" = -c ]; then [[ "$2" == *ovs_constants*CANARY_TABLE* ]] || exit 9; cat "%s/number"; exit; fi\n'
                            'echo run >> "%s/upstream"\nexit "$(cat "%s/rpc")"\n' % (self.dir, self.dir, self.dir))
        self.stub("neutron-openvswitch-agent", "exit 0\n")
        # the clock: the script's `date +%s` reads a file
        self.stub("date", 'cat "%s/now"\n' % self.dir)
        self.script = self.place(LIVENESS, script)
        self.start_script = self.place(START, start)
        self.stub_at(os.path.join(self.dir, "neutron-openvswitch-agent-readiness.sh"), "exit 0\n")
        self.put("rpc", "0")
        self.now = 1000000
        self.put("now", str(self.now))
        if number is not None:
            self.put("number", number)
        self.started = self.run(self.start_script)[0]
        self.wait(age)

    def place(self, name, text):
        p = os.path.join(self.dir, name)
        open(p, "w").write(text.replace("/tmp/", self.dir + "/").replace("/proc/", self.dir + "/proc/"))
        os.chmod(p, 0o755)
        return p

    def stub_at(self, p, body):
        open(p, "w").write("#!/bin/bash\n" + body)
        os.chmod(p, 0o755)

    def stub(self, name, body):
        self.stub_at(os.path.join(self.bin, name), body)

    def thread(self, number, where, moves, younger="hrtimer_nanosleep"):
        """a thread of the agent: where it waits, how often it has moved (None: as before). A younger thread sleeps as well"""
        pid = int(open(os.path.join(self.dir, "ovs-agent.pid")).read())
        for tid, w, m in ((pid, "futex_wait_queue", 7), (pid + number, where, moves), (pid + 141, younger, 7)):
            d = os.path.join(self.dir, "proc", str(pid), "task", str(tid))
            os.makedirs(d, exist_ok=True)
            open(os.path.join(d, "wchan"), "w").write(w)
            if m is not None:
                open(os.path.join(d, "status"), "w").write(
                    "Name:\tneutron-openvsw\nvoluntary_ctxt_switches:\t%d\nnonvoluntary_ctxt_switches:\t3\n" % m)

    def put(self, name, text):
        open(os.path.join(self.dir, name), "w").write(text)

    def flows(self, state, table="23"):
        p = os.path.join(self.dir, "flows")
        if state is None:
            if os.path.exists(p):
                os.unlink(p)
        else:
            self.put("flows", "OFPST_FLOW reply (OF1.3) (xid=0x2):\n"
                     + (" cookie=0x1, duration=9.1s, table=%s, n_packets=0, n_bytes=0, priority=0 actions=drop\n" % table if state else ""))

    def run(self, script=None):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], RPC_PROBE_TIMEOUT="60")
        r = subprocess.run(["bash", script or self.script], capture_output=True, text=True, env=env, timeout=60)
        return r.returncode, r.stdout

    def wait(self, seconds):
        self.now += seconds
        self.put("now", str(self.now))

    def upstream_runs(self):
        p = os.path.join(self.dir, "upstream")
        return len(open(p).read().split()) if os.path.exists(p) else 0


def cases(tmp, script, start):
    """what is wrong, as a list of (case, text)"""
    bad = []

    def want(case, got, expected):
        if got != expected:
            bad.append((case, "exit %s, expected %s" % (got, expected)))

    p = Pod(tmp, script, start)
    want("the start script runs", p.started, 0)
    p.flows(True)
    for _ in range(3):
        want("the flow is there", p.run()[0], 0)
        p.wait(30)
    asked = os.path.join(p.dir, "asked")
    if not os.path.exists(asked) or "br-int table=23" not in open(asked).read():
        bad.append(("the flow is there", "the script never asked Open vSwitch for table 23 of br-int"))
    p.flows(False)
    rc, out = p.run()
    want("the flow is gone", rc, 1)
    if rc == 1 and "Open vSwitch has restarted" not in out:
        bad.append(("the flow is gone", "the message does not say why"))
    p.flows(True)
    want("the flow is back", p.run()[0], 0)

    p = Pod(tmp, script, start, age=30)
    p.flows(False)
    want("30 s after the start, no flow yet", p.run()[0], 0)
    p.wait(540)
    want("570 s after the start, no flow yet", p.run()[0], 0)
    p.wait(30)
    want("600 s after the start, still no flow", p.run()[0], 1)
    p.run(p.start_script)
    want("first check of the new process, no flow yet", p.run()[0], 0)
    p.flows(True)
    want("the new process has written the flow", p.run()[0], 0)
    p.flows(False)
    want("the flow is gone again", p.run()[0], 1)
    p.run(p.start_script)
    want("first check after that restart", p.run()[0], 0)

    # the loop's thread: known after 5 checks, then it stands still
    def known(talk=ECHO, sleeps=True):
        q = Pod(tmp, script, start)
        q.flows(True)
        q.put("talk", talk)
        where = "hrtimer_nanosleep" if sleeps else "futex_wait_queue"
        q.thread(31, where, 100, where)
        for n in range(6):
            want("the loop moves", q.run()[0], 0)
            q.thread(31, where, 101 + n, where)
            q.wait(30)
        q.run()
        q.thread(31, "futex_wait_queue", None)
        return q

    p = known()
    p.wait(690)
    want("the loop stands still for 690 s", p.run()[0], 0)
    p.wait(60)
    rc, out = p.run()
    want("the loop stands still for 750 s", rc, 1)
    if rc == 1 and "has not moved" not in out:
        bad.append(("the loop stands still", "the message does not say why"))
    p.thread(31, "futex_wait_queue", 999)
    want("the loop moves again", p.run()[0], 0)
    p.wait(690)
    want("690 s after that", p.run()[0], 0)
    p.wait(60)
    want("750 s after that", p.run()[0], 1)
    p.run(p.start_script)
    want("first check of the new process, after a hung loop", p.run()[0], 0)
    for case, q in (("the agent still asks Open vSwitch", known(ASKS)), ("the agent still writes flows", known(WRITES)),
                    ("no thread was ever seen sleeping", known(sleeps=False))):
        q.wait(3000)
        want("still for 50 minutes, but " + case, q.run()[0], 0)
    p = known()
    os.unlink(os.path.join(p.dir, "talk"))
    p.wait(3000)
    want("still for 50 minutes, but we cannot listen", p.run()[0], 0)

    p = Pod(tmp, script, start, number=None, age=700)
    want("the start script runs without the constant", p.started, 0)
    p.flows(False)
    want("the number of the table is not known", p.run()[0], 0)

    p = Pod(tmp, script, start, number="24")
    p.flows(True, "24")
    want("another number, the flow is there", p.run()[0], 0)
    p.flows(True, "23")
    want("another number, the flow is gone", p.run()[0], 1)

    p = Pod(tmp, script, start)
    p.flows(True)
    want("the flow is there before", p.run()[0], 0)
    p.flows(None)
    want("Open vSwitch does not answer", p.run()[0], 0)

    p = Pod(tmp, script, start)
    p.flows(True)
    for _ in range(20):
        p.run()
        p.wait(30)
    if p.upstream_runs() not in (1, 2):
        bad.append(("upstream's check once in 10 minutes", "ran %d times in 10 minutes" % p.upstream_runs()))

    p = Pod(tmp, script, start, age=90)
    p.flows(True)
    p.run()
    if p.upstream_runs():
        bad.append(("upstream's check waits for 120 s", "ran 90 s after the start"))

    p = Pod(tmp, script, start)
    p.flows(True)
    p.put("rpc", "1")
    for n, code in ((1, 0), (2, 0), (3, 1)):
        want("upstream's check fails for the %d. time" % n, p.run()[0], code)
        p.wait(30)
        want("30 s after failure %d" % n, p.run()[0], code)
        p.wait(570)
    p.run(p.start_script)
    p.wait(120)
    want("first check of the new process, after three failures of the old one", p.run()[0], 0)

    p = Pod(tmp, script, start)
    p.flows(True)
    p.stub("timeout", 'echo "$1" >> "%s/limits"\nshift\nif [ "$1" = python ]; then exit 124; fi\nexec "$@"\n' % p.dir)
    for _ in range(5):
        want("RabbitMQ away, upstream's check does not end", p.run()[0], 0)
        p.wait(600)
    limits = os.path.join(p.dir, "limits")
    if not os.path.exists(limits) or "120" not in open(limits).read().split():
        bad.append(("RabbitMQ away", "upstream's check is not given up after RPC_PROBE_TIMEOUT + 60 = 120 s"))

    p = Pod(tmp, script, start)
    p.flows(True)
    for rpc in ("1", "1", "0", "1", "1"):
        p.put("rpc", rpc)
        want("a pass between failures starts the count again", p.run()[0], 0)
        p.wait(600)
    return bad


def main():
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        docs = render(tmp)
        problems += probe_problems(docs)
        bins = [d["data"] for d in docs if d.get("kind") == "ConfigMap" and LIVENESS in (d.get("data") or {})]
        if len(bins) != 1 or START not in bins[0]:
            print("FAIL: %s and %s are not in one rendered ConfigMap" % (LIVENESS, START))
            return 1
        script, start = bins[0][LIVENESS], bins[0][START]
        bad = cases(tmp, script, start)
        problems += ["%s: %s" % b for b in bad]
        mutants = {
            "the flow check removed": (r'elif \[ -e .*; then', "elif false; then"),
            "the guard for an unknown number removed": (r'\[\[ "\$\{table\}" =~ \^\[0-9\]\+\$ \]\]', "true"),
            "an endless upstream check counted as a failure": (r' \|\| \[ "\$\{rc\}" -eq 124 \]', ""),
            "a silent Open vSwitch counted as no flow": (r"  set -o pipefail\n", ""),
            "no allowance for a slow start": (r'START_ALLOWANCE=600', "START_ALLOWANCE=0"),
            "an allowance without an end": (r' \|\| \[ \$\(\(now - started\)\) -ge "\$\{START_ALLOWANCE\}" \]', ""),
            "a loop that stands still never judged": (r"if loop_hangs; then", "if false; then"),
            "a shorter limit than an RPC can take": (r"STILL_LIMIT=720", "STILL_LIMIT=590"),
            "an ECHO counted as the loop's": (r"BARRIER_REQUEST", "REQUEST"),
            "no listening before the verdict": (r' && \[ "\$\(listen\)" = silent \]', ""),
            "no listening counted as silence": (r'\[ "\$\{rc\[0\]\}" -eq 124 \] && echo silent \|\| echo unknown', "echo silent"),
            "the youngest sleeping thread taken for the loop": (r"sort -n\)", "sort -rn)"),
            "a loop that moved is not noticed": (r'if \[ "\$\{moves\}" != "\$\{last\}" \]', 'if [ -z "${last}" ]'),
        }
        for name, (pat, new) in sorted(mutants.items()):
            text, n = re.subn(pat, new, script)
            if n != 1:
                problems.append("mutant '%s': its text is %d times in the script, so the mutant proves nothing" % (name, n))
            elif not cases(tmp, text, start):
                problems.append("mutant '%s' passes every case: the cases do not see it" % name)
    for p in problems:
        print("FAIL: " + p)
    if problems:
        return 1
    print("OK: a hung OVS agent is restarted, a healthy one is not: 1 probe, %d mutants caught" % len(mutants))
    return 0


if __name__ == "__main__":
    sys.exit(main())
