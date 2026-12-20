#!/usr/bin/env python3
"""Every agent derives its OpenStack `host` through one rule: the FQDN, else the Kubernetes node name.

    hack/validate-agent-host.py [repo-root]
    hack/validate-agent-host.py --self-test [repo-root]

The defect. Inside a tenant's virtual cluster the synced hostNetwork pod has dnsPolicy None and only `*.cluster.local`
search domains, so `hostname --fqdn` printed nothing and neutron-openvswitch-agent got `host = ` and crash-looped
("is not a valid host address"). neutron's agent host and nova-compute's host must also agree on one node (port binding
matches them), so the fix is one rule in charts/helm-toolkit (helm-toolkit.scripts.agent_host) that nova, neutron, manila
and libvirt all include: hostname --fqdn when it prints a value, else $NODE_NAME (spec.nodeName), else refuse, and one
line saying which source was used. Checked here:

  1. NO COPY OF THE COMMAND. No file under blueprints/ or charts/ runs `hostname --fqdn` / `hostname -f`, comments and
     values defaults included, except the helper's own file. A copy would bypass the fallback again.
  2. THE ENV IS DELIVERED. Each chart is rendered with the values that turn its agents on (neutron: the default agents,
     sriov, the ovn agents and the ironic agent, and a byLabel override DaemonSet for every OVS-family agent; nova, with
     and without a byLabel override; manila as a Deployment and as a StatefulSet; libvirt with vnc_tls). Every container
     whose rendered script runs the helper has NODE_NAME from fieldRef spec.nodeName, and every container named in
     CASES is found running it (a case that finds none measures nothing).
  3. THE RULE RUNS. The helper block, extracted from every rendered script that has it, is identical across scripts,
     and is run under `bash -ex` with a stand-in `hostname`: (a) --fqdn prints node1.example.internal: host is that, and
     the file each script writes is byte-for-byte what `host = $(hostname --fqdn)` wrote before; (b) --fqdn prints
     nothing and exits 0: host is $NODE_NAME; (c) --fqdn exits non-zero with stderr: host is $NODE_NAME; (d) both
     empty or NODE_NAME unset: non-zero exit, a message naming both sources. A log line names the source used.

  4. THE PROBES READ THE SAME HOST. A readiness or liveness probe that runs health-probe.py with --use-fqdn named the RPC
     server by recomputing the FQDN, so an agent registered under its node name would have been probed under another
     name. Every such probe of a pod whose init writes the host file passes that file as a --config-file, from a
     volume the init container and the probe's container share, and the rendered probe code names the server by the
     configured `host` (registering the option: an unregistered one raises and the probe's catch-all calls it a pass),
     falling back to socket.getfqdn() / gethostname() only when none is configured. The rendered function is run with a
     stand-in config (host=node1) whose getfqdn answers something else: the target is node1; with no host it is what
     it was before.

--self-test also runs two mutants on a copy: a template that calls `hostname --fqdn` again must fail part 1, and a
DaemonSet whose NODE_NAME env is dropped must fail part 2, and a probe that no longer reads the host file must fail
part 4.

Fails when helm or PyYAML is missing, when no file was scanned, and when a render or a case finds nothing to check.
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
if shutil.which("helm") is None:
    print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
    sys.exit(2)

HELPER = os.path.join("charts", "helm-toolkit", "templates", "scripts", "_agent_host.sh.tpl")
COMMAND = re.compile(r"hostname\s+(--fqdn|--long|-f)(?![A-Za-z0-9_-])")
SKIP_DIRS = {".git", "node_modules", "__pycache__"}

# (chart, label, values, [(workload-name-prefix, container, minimum workloads)]): every pair must be found running the
# helper in at least that many workloads (a byLabel override renders one more DaemonSet per label than the default).
OVERRIDE_LABEL = [{"label": {"key": "gate-pool", "values": ["a"]}, "conf": {}}]
CASES = [
    ("neutron", "default agents + sriov", {"network": {"backend": ["openvswitch", "sriov"]}}, [
        ("neutron-ovs-agent", "neutron-ovs-agent-init", 1),
        ("neutron-l3-agent", "neutron-l3-agent-init", 1),
        ("neutron-dhcp-agent", "neutron-dhcp-agent-init", 1),
        ("neutron-metadata-agent", "neutron-metadata-agent-init", 1),
        ("neutron-sriov-agent", "neutron-sriov-agent-init", 1)]),
    ("neutron", "ovn agents + ironic agent", {"network": {"backend": ["ovn"]}, "manifests": {
        "daemonset_ovn_agent": True, "daemonset_ovn_metadata_agent": True, "daemonset_ovn_vpn_agent": True,
        "deployment_ironic_agent": True}}, [
        ("neutron-ovn-agent", "neutron-metadata-agent-init", 1),
        ("neutron-ovn-metadata-agent", "neutron-metadata-agent-init", 1),
        ("neutron-ovn-vpn-agent", "ovn-vpn-agent-init", 1),
        ("neutron-ironic-agent", "neutron-ironic-agent-init", 1)]),
    ("neutron", "byLabel override DaemonSets", {
        "network": {"backend": ["openvswitch", "sriov"]},
        "conf": {"overrides": {
            "neutron_ovs-agent": {"labels": OVERRIDE_LABEL},
            "neutron_l3-agent": {"labels": OVERRIDE_LABEL},
            "neutron_dhcp-agent": {"labels": OVERRIDE_LABEL},
            "neutron_metadata-agent": {"labels": OVERRIDE_LABEL},
            "neutron_sriov-agent": {"labels": OVERRIDE_LABEL}}}}, [
        ("neutron-ovs-agent", "neutron-ovs-agent-init", 2),
        ("neutron-l3-agent", "neutron-l3-agent-init", 2),
        ("neutron-dhcp-agent", "neutron-dhcp-agent-init", 2),
        ("neutron-metadata-agent", "neutron-metadata-agent-init", 2),
        ("neutron-sriov-agent", "neutron-sriov-agent-init", 2)]),
    ("nova", "compute", {}, [("nova-compute", "nova-compute-init", 1)]),
    ("nova", "compute byLabel override", {"conf": {"overrides": {"nova_compute": {"labels": OVERRIDE_LABEL}}}},
     [("nova-compute", "nova-compute-init", 2)]),
    ("manila", "share Deployment", {}, [("manila-share", "manila-share-init", 1)]),
    ("manila", "share StatefulSet", {"manifests": {"deployment_share": False, "statefulset_share": True}},
     [("manila-share", "manila-share-init", 1)]),
    ("libvirt", "vnc_tls", {"conf": {"qemu": {"vnc_tls": "1"}}}, [("libvirt", "cert-init-vnc", 1)]),
]
CHARTS = sorted({c[0] for c in CASES})
POD_KINDS = ("DaemonSet", "Deployment", "StatefulSet", "Job", "CronJob")

failures = []
rendered_scripts = []  # (label, script name, text)


def fail(msg):
    failures.append(msg)


def scan(root):
    """Part 1: every file under blueprints/ and charts/ that runs the command, other than the helper."""
    scanned, hits = 0, []
    for top in ("blueprints", "charts"):
        for d, dirs, files in os.walk(os.path.join(root, top)):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in files:
                p = os.path.join(d, f)
                rel = os.path.relpath(p, root)
                try:
                    text = open(p, encoding="utf-8").read()
                except (UnicodeDecodeError, OSError):
                    continue
                scanned += 1
                if rel == HELPER:
                    continue
                for n, line in enumerate(text.split("\n"), 1):
                    if COMMAND.search(line):
                        hits.append("%s:%d: %s" % (rel, n, line.strip()[:120]))
    if scanned == 0:
        fail("1: no file was scanned under %s/{blueprints,charts}, so nothing was checked" % root)
    helper = os.path.join(root, HELPER)
    if not os.path.isfile(helper):
        fail("1: %s does not exist: the one rule agents share is missing" % HELPER)
    elif not COMMAND.search(open(helper).read()):
        fail("1: %s no longer calls hostname --fqdn, so the helper has no first source" % HELPER)
    for h in hits:
        fail("1: `hostname --fqdn` outside the helper (%s) -- include helm-toolkit.scripts.agent_host instead: %s"
             % (HELPER, h))
    return scanned


def stage(root, chart, tmp):
    src = os.path.join(root, "blueprints", chart, "chart")
    w = os.path.join(tmp, chart)
    shutil.copytree(src, w)
    cy = os.path.join(w, "Chart.yaml")
    text = open(cy).read()
    open(cy, "w").write(text.replace("CHART_VERSION", "0.0.0-gate"))
    os.makedirs(os.path.join(w, "charts"), exist_ok=True)
    shutil.copytree(os.path.join(root, "charts", "helm-toolkit"), os.path.join(w, "charts", "helm-toolkit"))
    return w


def render(chart_dir, name, files):
    args = ["helm", "template", name, chart_dir, "--namespace", "openstack", "--kube-version", "1.36.0"]
    for f in files:
        args += ["-f", f]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        return None, r.stderr.strip()[:300]
    return [d for d in yaml.safe_load_all(r.stdout) if d], None


def node_name_ok(c):
    for e in c.get("env") or []:
        if e.get("name") == "NODE_NAME":
            return (e.get("valueFrom") or {}).get("fieldRef", {}).get("fieldPath") == "spec.nodeName" \
                and "value" not in e
    return False


# Workloads whose init runs the helper but whose probes are not health-probe.py with --use-fqdn.
NO_AGENT_PROBE = ("neutron-ironic-agent", "manila-share", "libvirt")


def volume_of(container, path):
    """The volume holding `path` in the container: the mount with the longest mountPath that is a prefix of it."""
    best = None
    for m in container.get("volumeMounts") or []:
        mp = m["mountPath"].rstrip("/")
        if (path == mp or path.startswith(mp + "/")) and (best is None or len(mp) > len(best[0])):
            best = (mp, m["name"])
    return best[1] if best else None


def check_case(root, chart_dir, tmp, chart, label, values, expect):
    files = []
    if chart == "manila":
        files.append(os.path.join(root, "hack", "share-backend-operator-example.yaml"))
    if values:
        f = os.path.join(tmp, "values-%d.yaml" % len(os.listdir(tmp)))
        yaml.safe_dump(values, open(f, "w"), default_flow_style=False)
        files.append(f)
    docs, err = render(chart_dir, chart, files)
    tag = "%s (%s)" % (chart, label)
    if docs is None:
        fail("2: %s does not render: %s" % (tag, err))
        return
    scripts = {}
    for d in docs:
        if d.get("kind") in ("ConfigMap", "Secret"):
            for k, v in list((d.get("data") or {}).items()) + list((d.get("stringData") or {}).items()):
                if isinstance(v, str):
                    scripts.setdefault(k, []).append(v)
    found = {}
    probed = {}
    for d in docs:
        if d.get("kind") not in POD_KINDS:
            continue
        spec = d["spec"]
        spec = spec.get("jobTemplate", {}).get("spec", spec)
        pod = spec["template"]["spec"]
        written = {}  # host file path -> volume the init container writes it into
        for c in pod.get("initContainers") or []:
            cmd = (c.get("command") or [None])[0]
            if not cmd:
                continue
            key = next((m["subPath"] for m in c.get("volumeMounts") or [] if m.get("mountPath") == cmd
                        and m.get("subPath")), os.path.basename(cmd))
            for text in scripts.get(key, []):
                m = re.search(r"^agent_host=.*?^fi\n.*?^\S* ?tee > (\S+) << EOF", text, re.M | re.S)
                if m:
                    written[m.group(1)] = volume_of(c, m.group(1))
        for c in pod.get("containers") or []:
            argv = []
            for kind in ("livenessProbe", "readinessProbe", "startupProbe"):
                argv_c = ((c.get(kind) or {}).get("exec") or {}).get("command") or []
                argv += argv_c
                for a in argv_c[:1]:
                    key = next((m["subPath"] for m in c.get("volumeMounts") or [] if m.get("mountPath") == a
                                and m.get("subPath")), None)
                    for text in scripts.get(key, []) if key else []:
                        argv += text.replace("\\\n", " ").split()
            if "/tmp/health-probe.py" not in argv or "--use-fqdn" not in argv or not written:
                continue
            probed[(d["metadata"]["name"], c["name"])] = True
            for path, vol in written.items():
                reads = [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == "--config-file"]
                if path not in reads:
                    fail("4: %s: %s/%s probes with --use-fqdn but does not read the host file %s the init wrote "
                         "(--config-file args: %s)" % (tag, d["metadata"]["name"], c["name"], path, reads))
                elif volume_of(c, path) != vol:
                    fail("4: %s: %s/%s reads %s from volume %r but the init container wrote it into %r"
                         % (tag, d["metadata"]["name"], c["name"], path, volume_of(c, path), vol))
        for c in (pod.get("initContainers") or []) + (pod.get("containers") or []):
            cmd = (c.get("command") or [None])[0]
            if not cmd:
                continue
            key = None
            for m in c.get("volumeMounts") or []:
                if m.get("mountPath") == cmd and m.get("subPath"):
                    key = m["subPath"]
            for text in scripts.get(key or os.path.basename(cmd), []):
                if not COMMAND.search(text):
                    continue
                rendered_scripts.append((tag, key or cmd, text))
                found.setdefault((d["metadata"]["name"], c["name"]), 0)
                found[(d["metadata"]["name"], c["name"])] += 1
                if not node_name_ok(c):
                    fail("2: %s: %s/%s runs the agent-host helper (%s) but has no NODE_NAME from fieldRef "
                         "spec.nodeName" % (tag, d["metadata"]["name"], c["name"], key or cmd))
                break
    for prefix, cname, minimum in expect:
        if prefix not in NO_AGENT_PROBE and not [1 for (w, c) in probed if w.startswith(prefix)]:
            fail("4: %s: no probe of %s* runs health-probe.py with --use-fqdn, so its host file was never checked"
                 % (tag, prefix))
        n = len([1 for (w, c) in found if w.startswith(prefix) and c == cname])
        if n < minimum:
            fail("2: %s: %d workload(s) named %s* run the helper in container %s, want at least %d (found: %s)"
                 % (tag, n, prefix, cname, minimum, sorted(found) or "none"))


def helper_block(text):
    m = re.search(r'^agent_host=\$\(hostname --fqdn.*?^fi\n', text, re.M | re.S)
    return m.group(0) if m else None


STUB = """#!/bin/bash
case "$HN_MODE" in
  fqdn)  if [ "$1" = "--fqdn" ]; then echo node1.example.internal; else echo node1; fi ;;
  empty) [ "$1" = "--fqdn" ] || echo node1 ;;
  fail)  echo "hostname: Name or service not known" >&2; exit 1 ;;
esac
"""


def run_block(block, tmp, mode, node_name):
    d = tempfile.mkdtemp(dir=tmp)
    open(os.path.join(d, "hostname"), "w").write(STUB)
    os.chmod(os.path.join(d, "hostname"), 0o755)
    script = os.path.join(d, "block.sh")
    open(script, "w").write("set -ex\n" + block + 'echo "HOST=${agent_host}"\n')
    env = {"PATH": d + ":/usr/bin:/bin", "HN_MODE": mode}
    if node_name is not None:
        env["NODE_NAME"] = node_name
    return subprocess.run(["bash", script], capture_output=True, text=True, env=env)


def host_of(r):
    return (re.findall(r"^HOST=(.*)$", r.stdout, re.M) or [None])[-1]


def check_rule(tmp):
    if not rendered_scripts:
        fail("3: no rendered script ran the helper, so the rule was never run")
        return 0
    blocks = {}
    for tag, name, text in rendered_scripts:
        b = helper_block(text)
        if b is None:
            fail("3: %s %s: the rendered script runs hostname --fqdn but has no helper block" % (tag, name))
            continue
        blocks.setdefault(b, []).append("%s %s" % (tag, name))
    if len(blocks) != 1:
        fail("3: the helper block differs between scripts (%d variants): every agent must include the one helper: %s"
             % (len(blocks), "; ".join("%s" % v[:2] for v in blocks.values())))
    if not blocks:
        return 0
    block = max(blocks, key=lambda b: len(blocks[b]))
    ran = 0
    r = run_block(block, tmp, "fqdn", "node-name-1")
    ran += 1
    if r.returncode != 0 or host_of(r) != "node1.example.internal" or "hostname --fqdn" not in r.stdout:
        fail("3a: --fqdn prints node1.example.internal: host=%r exit=%d, want that name with a log line naming "
             "hostname --fqdn: %s" % (host_of(r), r.returncode, r.stdout.strip()[-200:]))
    r = run_block(block, tmp, "empty", "node-name-1")
    ran += 1
    if r.returncode != 0 or host_of(r) != "node-name-1" or "NODE_NAME" not in r.stdout:
        fail("3b: --fqdn prints nothing: host=%r exit=%d, want node-name-1 with a log line naming NODE_NAME: %s"
             % (host_of(r), r.returncode, r.stdout.strip()[-200:]))
    r = run_block(block, tmp, "fail", "node-name-1")
    ran += 1
    if r.returncode != 0 or host_of(r) != "node-name-1":
        fail("3c: --fqdn fails: host=%r exit=%d, want node-name-1: %s" % (host_of(r), r.returncode, r.stderr.strip()[-200:]))
    for mode, nn, what in (("empty", "", "NODE_NAME empty"), ("fail", None, "NODE_NAME unset")):
        r = run_block(block, tmp, mode, nn)
        ran += 1
        if r.returncode == 0 or host_of(r) is not None or "hostname --fqdn" not in r.stderr or "NODE_NAME" not in r.stderr:
            fail("3d: both sources empty (%s): exit=%d host=%r, want non-zero with a message naming hostname --fqdn "
                 "and NODE_NAME: %s" % (what, r.returncode, host_of(r), r.stderr.strip()[-200:]))
    return ran


PROBE_STUB = """
class _Conf(object):
    def __init__(self, host):
        self.host = host
class _Cfg(object):
    def __init__(self, host):
        self.CONF = _Conf(host)
class _Socket(object):
    @staticmethod
    def getfqdn():
        return "recomputed.example.internal"
    @staticmethod
    def gethostname():
        return "recomputed"
"""


def probe_function(source, name):
    m = re.search(r"^def %s\(.*?(?=^\S)" % name, source, re.M | re.S)
    return m.group(0) if m else None


def check_probes(root, tmp):
    """Part 4, behaviour: the rendered probes name the server by the configured host."""
    ran = 0
    for chart, args in (("neutron", (True,)), ("nova", ("compute", True))):
        d = os.path.join(tmp, "probe-" + chart)
        os.makedirs(d)
        shutil.copytree(os.path.join(root, "blueprints", chart, "chart"), os.path.join(d, chart))
        cy = os.path.join(d, chart, "Chart.yaml")
        text = open(cy).read()
        open(cy, "w").write(text.replace("CHART_VERSION", "0.0.0-gate"))
        os.makedirs(os.path.join(d, chart, "charts"))
        shutil.copytree(os.path.join(root, "charts", "helm-toolkit"), os.path.join(d, chart, "charts", "helm-toolkit"))
        docs, err = render(os.path.join(d, chart), chart, [])
        if docs is None:
            fail("4: %s does not render for its probe: %s" % (chart, err))
            continue
        src = next((x["data"]["health-probe.py"] for x in docs if x.get("kind") == "ConfigMap"
                    and "health-probe.py" in (x.get("data") or {})), None)
        fn = probe_function(src or "", "_get_hostname")
        if not fn:
            fail("4: %s: the rendered health-probe.py has no _get_hostname" % chart)
            continue
        if chart == "neutron" and not re.search(r"register_opt\(cfg\.StrOpt\('host'\)\)", src):
            fail("4: neutron's rendered health-probe.py never registers the `host` option, so reading it raises and the "
                 "probe's catch-all reports success")
        for host, want_fqdn, want_short in (("node1", "node1", "node1"), (None, "recomputed.example.internal", None)):
            ns = {}
            exec(PROBE_STUB + "\ncfg = _Cfg(%r)\nsocket = _Socket\n" % host + fn, ns)
            got = ns["_get_hostname"](*args)
            ran += 1
            if got != want_fqdn:
                fail("4: %s probe with host=%r and a getfqdn answering something else targets %r, want %r"
                     % (chart, host, got, want_fqdn))
        ns = {}
        exec(PROBE_STUB + "\ncfg = _Cfg(None)\nsocket = _Socket\n" + fn, ns)
        got = ns["_get_hostname"](*(args[:-1] + (False,)))
        ran += 1
        if got != "recomputed":
            fail("4: %s probe with no host and use_fqdn false targets %r, want today's gethostname" % (chart, got))
    return ran


def check_identical(tmp):
    """3a again, on the file each script writes: the helper's output is what `$(hostname --fqdn)` wrote before."""
    seen, ran = set(), 0
    for tag, name, text in rendered_scripts:
        m = re.search(r"(^agent_host=.*?^fi\n)(.*?^EOF\n)", text, re.M | re.S)
        if not m or not re.search(r"^\S* ?tee > (\S+) << EOF", m.group(2), re.M):
            continue
        if name in seen:
            continue
        seen.add(name)
        new = m.group(1) + m.group(2)
        old = m.group(2).replace("${agent_host}", "$(hostname --fqdn)")
        outs = []
        for body in (new, old):
            d = tempfile.mkdtemp(dir=tmp)
            open(os.path.join(d, "hostname"), "w").write(STUB)
            os.chmod(os.path.join(d, "hostname"), 0o755)
            target = os.path.join(d, "out.conf")
            sh = re.sub(r"tee > \S+ << EOF", "tee > " + target + " << EOF", body)
            open(os.path.join(d, "s.sh"), "w").write("set -ex\n" + sh)
            subprocess.run(["bash", os.path.join(d, "s.sh")], capture_output=True, text=True,
                           env={"PATH": d + ":/usr/bin:/bin", "HN_MODE": "fqdn"})
            outs.append(open(target).read() if os.path.exists(target) else None)
        ran += 1
        if outs[0] is None or outs[0] != outs[1]:
            fail("3a: %s %s: with a working hostname --fqdn the written file is %r, and %r before"
                 % (tag, name, outs[0], outs[1]))
    if not seen:
        fail("3a: no rendered script writes a host file, so byte-identity with the old output was never checked")
    return ran


def run_checks(root):
    del failures[:]
    del rendered_scripts[:]
    scanned = scan(root)
    with tempfile.TemporaryDirectory() as tmp:
        staged = {c: stage(root, c, tmp) for c in CHARTS}
        for chart, label, values, expect in CASES:
            check_case(root, staged[chart], tmp, chart, label, values, expect)
        ran = check_rule(tmp)
        ident = check_identical(tmp)
        pran = check_probes(root, tmp)
    return scanned, len(CASES), ran, ident, pran


def mutate_copy(root, tmp):
    for sub in (os.path.join("charts", "helm-toolkit"),):
        shutil.copytree(os.path.join(root, sub), os.path.join(tmp, sub))
    for c in CHARTS:
        shutil.copytree(os.path.join(root, "blueprints", c, "chart"), os.path.join(tmp, "blueprints", c, "chart"))
    os.makedirs(os.path.join(tmp, "hack"), exist_ok=True)
    shutil.copy(os.path.join(root, "hack", "share-backend-operator-example.yaml"),
                os.path.join(tmp, "hack", "share-backend-operator-example.yaml"))


def self_test(root):
    ok = True
    for name, edit, want in (
            ("a template calls hostname --fqdn again", lambda t: open(os.path.join(
                t, "blueprints", "neutron", "chart", "templates", "bin", "_neutron-l3-agent-init.sh.tpl"), "a").write(
                    "\nx=$(hostname --fqdn)\n"), "1:"),
            ("a probe stops reading the host file", lambda t: _drop_probe_read(os.path.join(
                t, "blueprints", "neutron", "chart", "templates", "daemonset-l3-agent.yaml")), "4:"),
            ("a DaemonSet drops NODE_NAME", lambda t: _drop_env(os.path.join(
                t, "blueprints", "neutron", "chart", "templates", "daemonset-l3-agent.yaml")), "2:")):
        with tempfile.TemporaryDirectory() as t:
            mutate_copy(root, t)
            edit(t)
            run_checks(t)
            hit = [f for f in failures if f.startswith(want)]
            print("self-test: %s: %s" % (name, "caught" if hit else "NOT CAUGHT"))
            ok = ok and bool(hit)
    return ok


def _drop_env(path):
    t = open(path).read()
    n = t.count('{{ include "helm-toolkit.snippets.agent_host_env" $envAll | indent 12 }}')
    if n != 1:
        raise SystemExit("self-test: the l3 DaemonSet has %d agent_host_env includes, want 1" % n)
    open(path, "w").write(t.replace('{{ include "helm-toolkit.snippets.agent_host_env" $envAll | indent 12 }}',
                                    "            - name: UNRELATED\n              value: x"))


def _drop_probe_read(path):
    t = open(path).read()
    if t.count("    - /tmp/pod-shared/neutron-agent.ini\n") != 2:
        raise SystemExit("self-test: the l3 DaemonSet does not read the host file in both probes")
    open(path, "w").write(t.replace("    - /tmp/pod-shared/neutron-agent.ini\n", "    - /etc/neutron/l3_agent.ini\n"))


def main():
    args = [a for a in sys.argv[1:] if a != "--self-test"]
    root = os.path.abspath(args[0] if args else ".")
    if "--self-test" in sys.argv:
        if not self_test(root):
            print("FAIL: self-test: a mutant was not caught, so the gate measures nothing of it")
            sys.exit(1)
        print("OK: self-test")
        return
    scanned, ncases, nrule, nident, npr = run_checks(root)
    if failures:
        for f in failures:
            print("FAIL: " + f)
        sys.exit(1)
    print("OK: no `hostname --fqdn` outside the helper (%d files scanned); NODE_NAME from spec.nodeName in every container "
          "that runs it across %d render cases; the rule ran %d times and the written files matched the old output in %d "
          "script(s); probes read the configured host (%d stand-in runs)" % (scanned, ncases, nrule, nident, npr))


main()
