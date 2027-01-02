#!/usr/bin/env python3
"""RabbitMQ 4.x for both messaging backends: the broker, its pods in every client's host list, quorum queues for every
client (issues #309 phase H2b, #618).

    hack/validate-messaging-operator.py [repo-root]

messaging.backend chart (the default) renders the rabbitmq chart's StatefulSet; operator renders a RabbitmqCluster
(krateo-blueprints/rabbitmq-operator-blueprint) instead. Both run RabbitMQ 4.x, which refuses the transient non-exclusive
queues oslo.messaging declares unless they are quorum queues, and refuses policies naming classic mirroring (ha-*). So
each mode is three changes that only work together: the broker, the clients' host lists, and the clients' queue settings.

  1. THE LISTS ARE THE CHARTS'. haTopology.messagingQuorum is exactly the charts whose templates build a transport URL,
     haTopology.messagingOperator.name is the rabbitmq chart's operator.name default, and both brokers, the clients'
     rabbit-init image and the chart's cluster-wait image are RabbitMQ 4.x of one version.
  2. THE UMBRELLA SPECS. The lines of compositions.yaml that build a component's spec are rendered for every component:
       a. chart mode (messaging absent, or backend chart), with one and with three RabbitMQ replicas: rabbitmq gains
          nothing (broker.replaceExisting with messaging.replaceBroker); every component in haTopology.messaging gains
          hosts.default messagingService and statefulset {messagingStatefulset, N}; every one in messagingByService and
          messagingScrape the hosts; every one in messagingQuorum quorum_queues, the settings of b, and secret_suffix
          <statefulset>-<N>; nothing else moves. Without the rabbitmq component (profile identity) nothing moves at all;
       b. operator mode, with one and with three RabbitMQ replicas: rabbitmq gains operator {enabled, name}; every
          component in haTopology.messaging gains hosts.default <name>-nodes and statefulset {<name>-server, N}; every
          one in messagingByService gains the hosts; every one in messagingQuorum gains quorum_queues and
          conf.<component>.oslo_messaging_rabbit = messagingQuorumConf; nothing else moves;
       c. refused: rabbit_ha_queues true in a component's componentValues, and a statefulset override; the schema
          refuses an unknown backend.
  3. THE RABBITMQ CHART. With the operator spec it renders exactly one RabbitmqCluster (the name, a pinned image, the
     replicas, the ExternalSecret it names) and an ExternalSecret that reads the administrator's root, and none of the
     chart-mode objects (StatefulSet, Service, ConfigMaps, the cookie and admin Secrets). Against stand-in lookups on a
     live cluster: no rabbitmqclusters CRD is refused, naming the blueprint; the chart-mode StatefulSet present is
     refused as not a fresh install; the CRD present and no StatefulSet renders. At its defaults it renders no
     RabbitmqCluster.
  4. THE CLIENTS. Every chart in messagingQuorum is rendered with the operator spec and with the chart spec:
       - every transport URL it renders lists exactly the cluster's pods (statefulset holders) or its headless Service;
       - every [oslo_messaging_rabbit] it renders has no rabbit_ha_queues true, and at least one has every
         messagingQuorumConf value;
       - a rabbit-init's RABBITMQ_AUXILIARY_CONFIGURATION, where one is still rendered, has no ha-* key and keeps
         message-ttl (in operator mode rabbit-init is replaced by topology resources, whose Policies
         hack/validate-messaging-topology.py checks);
       - in chart mode, no <chart>-transport Secret is rendered or named without the suffix.

Fails when helm or PyYAML is missing, and when any part finds nothing to check.
"""
import base64
import configparser
import json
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
BP = os.path.join(ROOT, "blueprints")
UMBRELLA = os.path.join(BP, "openstack", "chart")
TOOLKIT = os.path.join(ROOT, "charts", "helm-toolkit")
NS = "openstack"
SUFFIX = "%s.svc.cluster.local" % NS


# OPERATOR_OBJECTS_DIR: hack/validate-operator-admission.py sets it to collect every rabbitmq.com object this gate
# renders from the umbrella's operator spec (never from a mutation), for a real API server to admit. Unset, nothing is
# written and the gate is unchanged.
EMIT = os.environ.get("OPERATOR_OBJECTS_DIR")


def _load(name):
    import importlib.util as _u
    _s = _u.spec_from_file_location(name, os.path.join(ROOT, "hack", name + ".py"))
    _m = _u.module_from_spec(_s)
    _s.loader.exec_module(_m)
    return _m


# render_identity (H2 run 2): every render this gate makes from the umbrella's operator spec must hold no two resources
# of one identity, which helm template accepts and helm install refuses.
LEDGER = _load("render_identity").Ledger(os.path.basename(__file__))


def emit(tag, docs):
    if not EMIT:
        return
    # rabbitmq.com objects, and the ExternalSecrets whose Secrets the operators' webhooks read (eso_model, #405).
    objs = [d for d in docs if d and (str(d.get("apiVersion", "")).partition("/")[:2] == ("rabbitmq.com", "/")
                                      or d.get("kind") == "ExternalSecret")]
    if objs:
        with open(os.path.join(EMIT, "%s.yaml" % tag), "w") as f:
            yaml.safe_dump_all(objs, f, default_flow_style=False, sort_keys=False)


if shutil.which("helm") is None:
    print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
    sys.exit(2)
failures = []
counts = {}
TRANSPORT_RX = re.compile(r"authenticated_transport_endpoint_uri_lookup|helm-toolkit\.utils\.transport_url|"
                          r"helm-toolkit\.utils\.transport_dropin")


# What the umbrella delivers for a chart's storage (#308): cinder's default refuses, so a chart render carries
# hack/gate_values.py's arguments (nothing for every other chart).
import importlib.util as _gv_util
import os as _gv_os
_gv_spec = _gv_util.spec_from_file_location(
    "gate_values", _gv_os.path.join(_gv_os.path.dirname(_gv_os.path.abspath(__file__)), "gate_values.py"))
gate_values = _gv_util.module_from_spec(_gv_spec)
_gv_spec.loader.exec_module(gate_values)


def fail(m):
    failures.append(m)


def stage(chart_dir, tmp, name):
    w = os.path.join(tmp, name)
    shutil.copytree(chart_dir, w)
    cy = os.path.join(w, "Chart.yaml")
    txt = open(cy).read()
    open(cy, "w").write(txt.replace("CHART_VERSION", "0.0.0-gate"))
    if "helm-toolkit" in txt:
        os.makedirs(os.path.join(w, "charts"), exist_ok=True)
        shutil.copytree(TOOLKIT, os.path.join(w, "charts", "helm-toolkit"))
    return w


def helm_template(chart, release, values):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump(values or {}, f)
    try:
        r = subprocess.run(["helm", "template", release, chart, "--namespace", NS, "--kube-version", "1.36.0",
                            *gate_values.helm_args(chart), "-f", f.name], capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    return r.returncode, r.stdout, r.stderr


def texts(d):
    if d.get("kind") == "Secret":
        for v in (d.get("data") or {}).values():
            try:
                yield base64.b64decode(v).decode("utf-8", "replace")
            except Exception:
                pass
        for v in (d.get("stringData") or {}).values():
            yield str(v)
        return

    def walk(n):
        if isinstance(n, dict):
            for v in n.values():
                yield from walk(v)
        elif isinstance(n, list):
            for v in n:
                yield from walk(v)
        elif isinstance(n, str):
            yield n
    yield from walk(d)


def merged(base, add):
    out = json.loads(json.dumps(base or {}))

    def rec(a, b):
        for k, v in b.items():
            if isinstance(v, dict) and isinstance(a.get(k), dict):
                rec(a[k], v)
            else:
                a[k] = v
    rec(out, add)
    return out


# --- 1 ---
def part1(uv, tmp):
    topo = uv["haTopology"]
    builds = set()
    for c in sorted(os.listdir(BP)):
        tdir = os.path.join(BP, c, "chart", "templates")
        if not os.path.isdir(tdir):
            continue
        tpl = ""
        for dp, _, fs in os.walk(tdir):
            for f in fs:
                tpl += open(os.path.join(dp, f), errors="replace").read()
        if TRANSPORT_RX.search(tpl):
            builds.add(c)
    if not builds:
        fail("1: no chart builds a transport URL; the scan found nothing")
    have = set(topo.get("messagingQuorum") or [])
    if builds - have:
        fail("1: haTopology.messagingQuorum misses %s, whose chart builds a transport URL: with operator mode it would "
             "declare classic queues RabbitMQ 4.x refuses" % ", ".join(sorted(builds - have)))
    if have - builds:
        fail("1: haTopology.messagingQuorum names %s, whose chart builds no transport URL" % ", ".join(sorted(have - builds)))
    rv = yaml.safe_load(open(os.path.join(BP, "rabbitmq", "chart", "values.yaml")))
    if (rv.get("operator") or {}).get("name") != topo["messagingOperator"]["name"]:
        fail("1: the rabbitmq chart's operator.name is %r, the umbrella's haTopology.messagingOperator.name %r"
             % ((rv.get("operator") or {}).get("name"), topo["messagingOperator"]["name"]))
    counts["1"] = len(builds)
    part1_versions(topo)
    return builds


# --- 2 ---
def version_of(image):
    m = re.search(r":(\d+)\.(\d+)\.(\d+)(?:[-@].*)?$", str(image or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def part1_versions(topo):
    """One RabbitMQ version, 4.x, in the server, the clients that administer it, and the operator's cluster."""
    rv = yaml.safe_load(open(os.path.join(BP, "rabbitmq", "chart", "values.yaml")))
    seen = {"rabbitmq images.tags.rabbitmq": rv["images"]["tags"].get("rabbitmq"),
            "rabbitmq images.tags.scripted_test": rv["images"]["tags"].get("scripted_test"),
            "rabbitmq operator.image": (rv.get("operator") or {}).get("image")}
    for c in topo["messagingQuorum"]:
        v = yaml.safe_load(open(os.path.join(BP, c, "chart", "values.yaml")))
        tag = ((v.get("images") or {}).get("tags") or {}).get("rabbit_init")
        if tag:
            seen["%s images.tags.rabbit_init" % c] = tag
    want = version_of(seen["rabbitmq images.tags.rabbitmq"])
    if not want or want[0] < 4:
        fail("1: the rabbitmq chart's server image %s is not a pinned RabbitMQ 4.x" % seen["rabbitmq images.tags.rabbitmq"])
    for k, img in sorted(seen.items()):
        if version_of(img) != want:
            fail("1: %s is %s, not the server's version %s: one RabbitMQ version in the broker and in what administers it"
                 % (k, img, ".".join(map(str, want or ()))))
        if k != "rabbitmq images.tags.rabbitmq" and not str(img).endswith("-management"):
            fail("1: %s is %s: only the -management image carries rabbitmqadmin" % (k, img))
    counts["versions"] = len(seen)


def spans():
    comp = open(os.path.join(UMBRELLA, "templates", "compositions.yaml")).read()
    start = comp.find("{{- $ov := ")
    ha = comp.find('include "osh.haValues"', start)
    ha_end = comp.find("{{- end }}", ha) if ha >= 0 else -1
    op = comp.find('include "osh.messagingValues"', start)
    op_end = comp.find("{{- end }}", op) if op >= 0 else -1
    if min(start, ha, ha_end, op, op_end) < 0 or op < ha_end:
        return None, None
    return comp[start:ha_end + len("{{- end }}")], comp[start:op_end + len("{{- end }}")]


def probe(u, vals):
    rc, out, err = helm_template(u, "openstack-gate", vals)
    if rc != 0:
        return None, err
    s = {"OP": {}, "BASE": {}}
    for line in out.splitlines():
        m = re.match(r"^# (OP|BASE)SPEC (\S+) (.*)$", line)
        if m:
            s[m.group(1)][m.group(2)] = json.loads(m.group(3))
    return s, ""


def part2(uv, tmp):
    topo = uv["haTopology"]
    name = topo["messagingOperator"]["name"]
    names = [c["name"] for c in uv["components"]]
    base_span, op_span = spans()
    if base_span is None:
        fail("2: compositions.yaml builds no spec through osh.messagingValues after the ha merge")
        return None, None
    u = stage(UMBRELLA, tmp, "umbrella")
    open(os.path.join(u, "templates", "zz-gate-mq-probe.yaml"), "w").write(
        '{{- $sel := splitList " " (include "osh.selected" (list $)) }}\n'
        '{{- $dr := include "osh.deregistration" (list $ (splitList " " (include "osh.selected" (list $))) (list)) | fromYaml }}\n{{- range $c := .Values.components }}\n' + base_span + '\n# BASESPEC {{ $c.name }} {{ $ov | toJson }}\n'
        '{{- end }}\n{{- range $c := .Values.components }}\n' + op_span +
        '\n# OPSPEC {{ $c.name }} {{ $ov | toJson }}\n{{- end }}\n')
    mq3 = {"rabbitmq": {"pod": {"replicas": {"server": 3}}}}
    chart, svc = topo["messagingStatefulset"], topo["messagingService"]
    nodes = "%s-nodes" % name
    server = "%s-server" % name
    # label: (values, operator mode, hosts, StatefulSet, replicas, what the rabbitmq component gains); None: nothing moves
    cases = {
        "absent": ({"profile": "full", "messaging": None}, False, svc, chart, 1, {}),
        "chart1": ({"profile": "full", "messaging": {"backend": "chart"}}, False, svc, chart, 1, {}),
        "chart3": ({"profile": "full", "messaging": {"backend": "chart"}, "componentValues": mq3}, False, svc, chart, 3, {}),
        "replace": ({"profile": "full", "messaging": {"replaceBroker": True}}, False, svc, chart, 1,
                    {"broker": {"replaceExisting": True}}),
        "op1": ({"profile": "full", "messaging": {"backend": "operator"}}, True, nodes, server, 1,
                {"operator": {"enabled": True, "name": name}}),
        "op3": ({"profile": "full", "messaging": {"backend": "operator"}, "componentValues": mq3}, True, nodes, server, 3,
                {"operator": {"enabled": True, "name": name}}),
        "identity": ({"profile": "identity"}, None, None, None, None, None),
    }
    specs = {}
    for k, c in cases.items():
        s, err = probe(u, c[0])
        if s is None:
            fail("2: the umbrella probe does not render with %s: %s" % (k, err.strip()[:300]))
            return None, None
        specs[k] = s
    for n in names:
        for k, (_, operator, hosts, sts, reps, broker) in cases.items():
            want = specs[k]["BASE"].get(n) or {}
            if operator is not None:
                add = dict(broker) if n == "rabbitmq" else {}
                om = {}
                if n in topo["messaging"]:
                    om["hosts"] = {"default": hosts}
                    om["statefulset"] = {"name": sts, "replicas": reps}
                if n in (topo.get("messagingByService") or []) + (topo.get("messagingScrape") or []):
                    om["hosts"] = {"default": hosts}
                if n in topo["messagingQuorum"]:
                    om["quorum_queues"] = True
                    if operator:
                        # Its service user (#309 C2): its entrypoint waits name its own User and Permission only.
                        om["operator"] = {"cluster": name, "serviceUser": n.replace("_", "-")}
                        # The umbrella writes this component's user projection when its rabbit-init runs (components[]
                        # rabbitmqInit and rabbitmqSecret not false; option 4), and passes the name the chart imports.
                        cc = next((c for c in uv["components"] if c["name"] == n), {})
                        if str(cc.get("rabbitmqInit")).lower() != "false" and str(cc.get("rabbitmqSecret")).lower() != "false":
                            om["operator"]["userSecret"] = "%s-rabbitmq-topology-user" % n.replace("_", "-")
                    else:
                        om["secret_suffix"] = "%s-%d" % (sts, reps)
                    add["conf"] = {n: {"oslo_messaging_rabbit": topo["messagingQuorumConf"]}}
                if om:
                    add["endpoints"] = {"oslo_messaging": om}
                want = merged(want, add)
            if (specs[k]["OP"].get(n) or {}) != want:
                fail("2%s: with %s %s's spec is %s, want %s" % (
                    "b" if operator else "a", k, n, json.dumps(specs[k]["OP"].get(n))[:300], json.dumps(want)[:300]))
    counts["2"] = len(names)
    for label, vals, needle in (
            ("rabbit_ha_queues true in nova's componentValues",
             {"messaging": {"backend": "operator"},
              "componentValues": {"nova": {"conf": {"nova": {"oslo_messaging_rabbit": {"rabbit_ha_queues": True}}}}}},
             "rabbit_ha_queues is true"),
            ("rabbit_ha_queues true in nova's componentValues, chart mode",
             {"profile": "full",
              "componentValues": {"nova": {"conf": {"nova": {"oslo_messaging_rabbit": {"rabbit_ha_queues": True}}}}}},
             "rabbit_ha_queues is true"),
            ("the RabbitMQ 3.10 broker's name in nova's componentValues, chart mode",
             {"profile": "full",
              "componentValues": {"nova": {"endpoints": {"oslo_messaging": {"statefulset": {
                  "name": topo["messagingLegacyStatefulset"], "replicas": 1}}}}}},
             "the RabbitMQ host list is the umbrella's"),
            ("a statefulset override in keystone's componentValues",
             {"messaging": {"backend": "operator"},
              "componentValues": {"keystone": {"endpoints": {"oslo_messaging": {"statefulset": {
                  "name": "%s-server" % name, "replicas": 1}}}}}},
             "the RabbitMQ host list is the umbrella's")):
        rc, _, err = helm_template(u, "openstack-gate", vals)
        if rc == 0:
            fail("2c: %s renders; it must be refused" % label)
        elif needle not in err:
            fail("2c: %s is refused, but not by this check: %s" % (label, err.strip()[:200]))
    rc, _, _ = helm_template(u, "openstack-gate", {"messaging": {"backend": "kafka"}})
    if rc == 0:
        fail("2c: messaging.backend kafka renders; the schema must allow only chart and operator")
    return specs["op3"]["OP"], specs["chart3"]["OP"]


# --- 3 ---
def part3(uv, spec, tmp):
    name = uv["haTopology"]["messagingOperator"]["name"]
    r = stage(os.path.join(BP, "rabbitmq", "chart"), tmp, "rabbitmq")
    rc, out, err = helm_template(r, "rabbitmq", spec)
    if rc != 0:
        fail("3: rabbitmq does not render with the operator spec: %s" % err.strip()[:300])
        return
    docs = [d for d in yaml.safe_load_all(out) if d]
    emit("rabbitmq-replicas3", docs)
    LEDGER.control(docs)
    LEDGER.check("rabbitmq (operator mode, 3 replicas)", docs)
    clusters = [d for d in docs if d.get("kind") == "RabbitmqCluster"]
    if len(clusters) != 1 or clusters[0]["metadata"]["name"] != name:
        fail("3: want exactly one RabbitmqCluster %s, got %s" % (name, [d["metadata"]["name"] for d in clusters]))
    else:
        s = clusters[0]["spec"]
        img = str(s.get("image") or "")
        if not re.match(r"^[^:]+:\d+\.\d+\.\d+", img):
            fail("3: the RabbitmqCluster's image %r is not pinned to a version: the clients' queue settings follow it" % img)
        if s.get("replicas") != 3:
            fail("3: the RabbitmqCluster runs %s replica(s), want the one source's 3" % s.get("replicas"))
        es_name = ((s.get("secretBackend") or {}).get("externalSecret") or {}).get("name")
        es = [d for d in docs if d.get("kind") == "ExternalSecret" and d["metadata"]["name"] == es_name]
        root = (((spec.get("endpoints") or {}).get("oslo_messaging") or {}).get("auth") or {}).get("user", {}).get(
            "passwordFrom", {})
        if not es:
            fail("3: the RabbitmqCluster names externalSecret %r, which the chart does not render" % es_name)
        else:
            refs = [(x["remoteRef"]["key"], x["remoteRef"]["property"]) for x in es[0]["spec"].get("data") or []]
            if refs != [(root.get("secret"), root.get("key"))]:
                fail("3: the default-user ExternalSecret reads %s, not the administrator's root %s/%s"
                     % (refs, root.get("secret"), root.get("key")))
            if "default_user.conf" not in es[0]["spec"]["target"]["template"]["data"]:
                fail("3: the default-user Secret has no default_user.conf, which the cluster-operator reads")
        ops = ((((s.get("override") or {}).get("statefulSet") or {}).get("spec") or {}).get("template") or {}).get("spec")
        if isinstance(ops, dict) and [c.get("name") for c in ops.get("containers") or []] != ["rabbitmq"]:
            fail("3: the RabbitmqCluster's override PodSpec must list exactly the container `rabbitmq` (the CRD requires "
                 "containers, so GKE refused it without (H2); the operator merges by name, so the name alone changes "
                 "nothing); got %s" % [c.get("name") for c in ops.get("containers") or []])
        if "requiredDuringSchedulingIgnoredDuringExecution" not in ((s.get("affinity") or {}).get("podAntiAffinity") or {}):
            fail("3: three quorum members without required hostname anti-affinity: one node's loss can take a majority")
        pdbs = [d for d in docs if d.get("kind") == "PodDisruptionBudget"]
        if len(pdbs) != 1 or pdbs[0]["spec"].get("maxUnavailable") != 1 or "minAvailable" in pdbs[0]["spec"] or \
                (pdbs[0]["spec"].get("selector") or {}).get("matchLabels") != {"app.kubernetes.io/name": name}:
            fail("3: three brokers need exactly one PodDisruptionBudget, maxUnavailable 1, on app.kubernetes.io/name: %s "
                 "(the cluster-operator renders none, so a drain could evict two); got %s" % (name, [p["spec"] for p in pdbs]))
        one = json.loads(json.dumps(spec))
        one.setdefault("pod", {}).setdefault("replicas", {})["server"] = 1
        rc1, out1, err1 = helm_template(r, "rabbitmq", one)
        if rc1 == 0:
            emit("rabbitmq-replicas1", list(yaml.safe_load_all(out1)))
            LEDGER.check("rabbitmq (operator mode, 1 replica)", out1)
        if rc1 != 0 or any(d and d.get("kind") == "PodDisruptionBudget" for d in yaml.safe_load_all(out1)):
            fail("3: a single broker renders a PodDisruptionBudget (or does not render): any budget there only blocks drains")
    leftovers = sorted("%s/%s" % (d["kind"], d["metadata"]["name"]) for d in docs
                       if d.get("kind") in ("StatefulSet", "Service", "ConfigMap")
                       or (d.get("kind") in ("Secret", "ExternalSecret") and ("cookie" in d["metadata"]["name"]
                                                                              or "admin-user" in d["metadata"]["name"])))
    if leftovers:
        fail("3: in operator mode the chart still renders chart-mode objects: %s" % leftovers)
    rc, out, _ = helm_template(r, "rabbitmq", {})
    if rc != 0 or any(d and d.get("kind") == "RabbitmqCluster" for d in yaml.safe_load_all(out)):
        fail("3: at its defaults the rabbitmq chart renders a RabbitmqCluster, or does not render")
    # The live-cluster refusals, with the lookups replaced by stand-ins.
    tpls = [os.path.join(r, "templates", f) for f in ("_operator.tpl", "_broker.tpl")]
    orig = {t: open(t).read() for t in tpls}
    crd = json.dumps({"metadata": {"name": "rabbitmqclusters.rabbitmq.com"}})
    new_name, old_name = uv["haTopology"]["messagingStatefulset"], uv["haTopology"]["messagingLegacyStatefulset"]

    def sts(n):
        return json.dumps({"metadata": {"name": n}})

    def with_lookups(crd_json, own_json, legacy_json):
        """Both files with each lookup replaced by a raw-string constant: the live-cluster witness true, and the CRD and
        the two StatefulSets as the given JSON ({} for absent)."""
        pats = (
            (r'lookup "apiextensions\.k8s\.io/v1" "CustomResourceDefinition" "" "compositiondefinitions\.core\.krateo\.io"',
             '`true`'),
            (r'lookup "apiextensions\.k8s\.io/v1" "CustomResourceDefinition" "" "rabbitmqclusters\.rabbitmq\.com" \| toJson',
             '`%s`' % crd_json),
            (r'lookup "apps/v1" "StatefulSet" \.Release\.Namespace \(include "rabbitmq\.broker_name" \.\) \| toJson',
             '`%s`' % own_json),
            (r'lookup "apps/v1" "StatefulSet" \.Release\.Namespace \(include "rabbitmq\.broker_legacy_name" \.\) \| toJson',
             '`%s`' % legacy_json),
        )
        done = dict(orig)
        for pat, rep in pats:
            hits = 0
            for t in done:
                done[t], n = re.subn(pat, lambda _m: rep, done[t])
                hits += n
            if hits != 1:
                return False
        if any(re.search(r"\blookup \"", x) for x in done.values()):
            return False
        for t, x in done.items():
            open(t, "w").write(x)
        return True

    for label, crd_json, own, legacy, needle in (
            ("no rabbitmqclusters CRD", "{}", "{}", "{}", "rabbitmq-operator-blueprint"),
            ("the chart-mode StatefulSet present", crd, sts(new_name), "{}", "fresh installs"),
            ("the RabbitMQ 3.10 StatefulSet present", crd, "{}", sts(old_name), "fresh installs"),
            ("the CRD present and no StatefulSet", crd, "{}", "{}", None)):
        if not with_lookups(crd_json, own, legacy):
            fail("3: the stand-in lookups could not replace every lookup in _operator.tpl and _broker.tpl; the refusals "
                 "were not checked")
            break
        rc, _, err = helm_template(r, "rabbitmq", spec)
        if needle is None and rc != 0:
            fail("3: %s is refused: %s" % (label, err.strip()[:200]))
        elif needle is not None and (rc == 0 or needle not in err):
            fail("3: %s must be refused naming %r; rc %d: %s" % (label, needle, rc, err.strip()[:200]))
    for t, x in orig.items():
        open(t, "w").write(x)
    counts["3"] = True


# --- 4 ---
def part4(uv, specs_op, builds, tmp, mode, sts, svc):
    topo = uv["haTopology"]
    want_pods = sorted("%s-%d.%s.%s:5672" % (sts, i, svc, SUFFIX) for i in range(3))
    want_svc = ["%s.%s:5672" % (svc, SUFFIX)]
    qconf = {k: str(v).lower() for k, v in topo["messagingQuorumConf"].items()}
    seen = {}
    for chart in sorted(topo["messagingQuorum"]):
        w = stage(os.path.join(BP, chart, "chart"), tmp, "c-%s-%s" % (mode, chart))
        rc, out, err = helm_template(w, chart + "-gate1234", specs_op.get(chart) or {})
        if rc != 0:
            fail("4: %s does not render with the %s spec: %s" % (chart, mode, err.strip()[:200]))
            continue
        docs = [d for d in yaml.safe_load_all(out) if d]
        LEDGER.check("%s (%s mode)" % (chart, mode), docs)
        if mode == "chart":
            suffixed = "%s-transport-%s-3" % (chart.replace("_", "-"), sts)
            if suffixed in out:
                counts["suffix"] = counts.get("suffix", 0) + 1
            named = [d["metadata"]["name"] for d in docs if d.get("kind") in ("Secret", "ExternalSecret")
                     and "-transport" in d["metadata"]["name"]]
            if [x for x in named if x != suffixed]:
                fail("4: %s renders the transport Secret %s, want %s: under a fixed name a pod can start on the previous "
                     "release's hosts" % (chart, named, suffixed))
        want = want_svc if chart in (topo.get("messagingByService") or []) else want_pods
        nurl = nsec = 0
        complete = False
        for d in docs:
            for text in texts(d):
                for line in text.splitlines():
                    if "rabbit://" in line and re.search(r"@[A-Za-z0-9.-]+:5672\b", line):
                        nurl += 1
                        hosts = sorted(re.findall(r"@([A-Za-z0-9.-]+:\d+)", line))
                        if hosts != want:
                            fail("4: %s renders a transport URL listing %s, want %s" % (chart, hosts, want))
                if "[oslo_messaging_rabbit]" in text:
                    cp = configparser.RawConfigParser(strict=False, interpolation=None)
                    try:
                        cp.read_string(text)
                    except configparser.Error:
                        continue
                    if not cp.has_section("oslo_messaging_rabbit"):
                        continue
                    nsec += 1
                    sec = {k: v.strip().lower() for k, v in cp.items("oslo_messaging_rabbit")}
                    if sec.get("rabbit_ha_queues") == "true":
                        fail("4: %s renders [oslo_messaging_rabbit] rabbit_ha_queues = true: oslo.messaging raises "
                             "RuntimeError with quorum queues" % chart)
                    if all(sec.get(k) == v for k, v in qconf.items()):
                        complete = True
            for c in (d.get("spec", {}).get("template", {}).get("spec", {}).get("containers") or []) \
                    if d.get("kind") == "Job" else []:
                for e in c.get("env") or []:
                    if e.get("name") == "RABBITMQ_AUXILIARY_CONFIGURATION":
                        aux = json.loads(e["value"])
                        for p in aux.get("policies") or []:
                            bad = [k for k in (p.get("definition") or {}) if k.startswith("ha-")]
                            if bad:
                                fail("4: %s's rabbit-init imports policy %s with %s, which RabbitMQ 4.x refuses"
                                     % (chart, p.get("name"), bad))
                            elif "message-ttl" not in (p.get("definition") or {}):
                                fail("4: %s's rabbit-init policy %s lost message-ttl" % (chart, p.get("name")))
        if chart in builds and not nurl:
            fail("4: %s builds a transport URL but renders none with the operator spec" % chart)
        if not complete:
            fail("4: %s renders no [oslo_messaging_rabbit] with every quorum setting (%d section(s) seen)" % (chart, nsec))
        seen[chart] = (nurl, nsec)
    counts["4 " + mode] = seen


# --- 5. the umbrella holds a component until its user projection exists (#309 H2 run 4, option 4) -----------------
def part5(tmp):
    """osh.messagingProjectionReady, rendered with a STAND-IN for osh.lookupSecret. helm template's lookup returns
    nothing, so an offline render emits no component that waits on a lookup at all: rendering the umbrella as is would
    show every component absent and prove nothing. The stand-in reads the Secrets from a gate-only value, gateSecrets,
    and a probe prints the gate's verdict per component, as hack/validate-ceph-consumer.py check 30 does for Ceph."""
    comp = open(os.path.join(UMBRELLA, "templates", "compositions.yaml")).read()
    if '{{- $mqReady := include "osh.messagingProjectionReady" (list $ $c) }}' not in comp or \
            not re.search(r'\{\{- if and \(eq \$crd "true"\) \(or \(and [^\n]*\(eq \$mqReady "true"\)\)[^\n]*\(eq \$exists "true"\)\)', comp):
        fail("5: compositions.yaml does not gate CREATION (beside the dependency gate, never an existing component) on "
             "$mqReady from osh.messagingProjectionReady")
    u = stage(UMBRELLA, tmp, "umbrella-p5")
    hp = os.path.join(u, "templates", "_helpers.tpl")
    h = open(hp).read()
    rx = re.compile(r'(\{\{- define "osh\.lookupSecret" -\}\}).*?(\{\{- end -\}\})', re.S)
    if not rx.search(h):
        fail("5: _helpers.tpl defines no osh.lookupSecret, so the gate cannot be stood in for")
        return
    open(hp, "w").write(rx.sub(lambda m: m.group(1) + "\n{{- index ((index . 0).Values.gateSecrets | default dict) (index . 1) "
                               "| default dict | toJson -}}\n" + m.group(2), h, count=1))
    open(os.path.join(u, "templates", "zz-gate-mq-ready-probe.yaml"), "w").write(
        '{{- $dr := include "osh.deregistration" (list $ (splitList " " (include "osh.selected" (list $))) (list)) | fromYaml }}\n{{- range $c := .Values.components }}\n'
        '{{ printf "\\n# MQREADY %s %s\\n" $c.name (include "osh.messagingProjectionReady" (list $ $c)) }}\n{{- end }}\n')
    base = {"profile": "full", "messaging": {"backend": "operator"},
            "componentValues": {"rabbitmq": {"pod": {"replicas": {"server": 3}}}}}
    lab = {"metadata": {"labels": {"rabbitmq.com/topology-operator": "true"}}}

    def verdicts(vals):
        rc, out, err = helm_template(u, "openstack-gate", vals)
        if rc != 0:
            fail("5: the umbrella does not render with the stand-in: %s" % err.strip()[:300])
            return {}
        return dict(re.findall(r"^# MQREADY (\S+) (\S+)$", out, re.M))
    cases = [
        ("operator mode, no Secret", base, {"heat": "false", "keystone": "true", "rabbitmq": "true"}),
        ("operator mode, the Secret without the operator label",
         merged(base, {"gateSecrets": {"heat-rabbitmq-topology-user": {"metadata": {"labels": {"x": "y"}}}}}),
         {"heat": "false"}),
        ("operator mode, the Secret labelled", merged(base, {"gateSecrets": {"heat-rabbitmq-topology-user": lab}}),
         {"heat": "true", "nova": "false"}),
        ("chart mode: no projection, nothing held", {"profile": "full"}, {"heat": "true", "nova": "true"}),
    ]
    n = 0
    for label, vals, want in cases:
        got = verdicts(vals)
        for comp_name, v in want.items():
            if got.get(comp_name) != v:
                fail("5: %s: osh.messagingProjectionReady for %s is %r, want %r" % (label, comp_name, got.get(comp_name), v))
            else:
                n += 1
    counts["5"] = n


def main():
    uv = yaml.safe_load(open(os.path.join(UMBRELLA, "values.yaml")))
    if not uv.get("components") or not (uv.get("haTopology") or {}).get("messagingQuorum"):
        print("FAILED MEASUREMENT: the umbrella lists no component or no haTopology.messagingQuorum")
        sys.exit(2)
    with tempfile.TemporaryDirectory() as tmp:
        builds = part1(uv, tmp)
        specs, chart_specs = part2(uv, tmp)
        if specs is not None:
            topo = uv["haTopology"]
            name = topo["messagingOperator"]["name"]
            part3(uv, specs.get("rabbitmq") or {}, tmp)
            part4(uv, specs, builds, tmp, "operator", "%s-server" % name, "%s-nodes" % name)
            part4(uv, chart_specs, builds, tmp, "chart", topo["messagingStatefulset"], topo["messagingService"])
        part5(tmp)
    for k in ("1", "versions", "2", "3", "4 operator", "4 chart", "suffix", "5"):
        if not counts.get(k):
            fail("part %s checked nothing" % k)
    for f in LEDGER.report():
        fail("identity: " + f)
    if failures:
        for f in failures:
            print("FAIL: " + f)
        sys.exit(1)
    print("OK: RabbitMQ 4.x, both backends: %d transport-URL charts listed, %d image(s) of one version; %d component specs "
          "(only the broker and its clients move, identity-only installs not at all); the RabbitmqCluster and its "
          "refusals; %d + %d client chart renders list the broker's pods and run quorum queues, their policies without "
          "ha-*, %d transport Secrets named after their hosts; the umbrella holds a component until "
          "its user projection exists, labelled (%d verdicts, lookup stood in); identity: %s" % (
              counts["1"], counts["versions"], counts["2"], len(counts["4 operator"]), len(counts["4 chart"]),
              counts["suffix"], counts["5"], LEDGER.summary()))


main()
