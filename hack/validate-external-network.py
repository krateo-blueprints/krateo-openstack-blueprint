#!/usr/bin/env python3
"""External networking (#307, P0): uplinks, the physnet MTU, and external networks as neutron-kog CRs.

    hack/validate-external-network.py [repo-root]

The umbrella's `external` input (README "External networks") does three independent things, and each is measured here by
rendering, never by reading the template text:

  external.uplinks   the NIC br-ex is wired to on each node: neutron's auto_bridge_add, with one helm-toolkit DaemonSet
                     override (and so one neutron-etc Secret and one OVS agent DaemonSet) per byLabel and byHost entry;
  external.mtu       ML2 physical_network_mtus external:<mtu>;
  external.networks  one NeutronNetwork and one NeutronSubnet CR per entry (neutron-kog, network.openstack.krateo.io),
                     which the controller creates; a vlan network also adds the vlan type driver.

  1. OFF IS BYTE-IDENTICAL. The umbrella is rendered next to a copy with every line of this feature cut out
     (templates/_external.tpl, templates/external-networks.yaml and the merge in compositions.yaml): the whole manifest
     and every component's spec are equal, for `external` absent, null, {} and holding only empty values. Switched on,
     only neutron's spec differs from the copy's.
  2. THE VALUE MAPPING. What the umbrella hands neutron (default only, byLabel only, byHost only, all three, the MTU, a
     vlan network, a flat one) and that an explicit componentValues entry wins.
  3. THE CHART. neutron rendered with those values: each override's own neutron-etc Secret carries its own
     auto_bridge_add and its DaemonSet selects exactly its nodes; ml2_conf.ini carries the MTU, the vlan type driver and
     the vlan physnet; L3, DHCP, metadata and netns cleanup select openstack-network-node, the others do not move.
  4. EACH RENDER REFUSAL fails the render naming the field, and the valid configuration renders. The refusals are:
     neutron not selected, kogCredentials off, no uplink, a duplicate name, an unknown physnet, vlan without a segment,
     flat with one, a bad cidr, a gateway outside the cidr, a pool out of order, a pool outside the cidr, a gateway inside
     a pool, overlapping pools.
  5. THE CRs. The README's example is rendered and the CRs' shape is asserted: apiVersion, kinds, names, namespace,
     provider fields (and no segment on a flat network), pools, DHCP off, and that every configurationRef and tokenRef
     names an object the same render holds.
  6. THE CLUSTER READS, with the lookups stood in for: a subnet waits for its network's id (and is listed in
     openstack-external-networks-pending, which the umbrella's health projection reads), keeps the id it was created with
     when the network cannot be read, and is never emitted with no id on a cluster; on a cluster the render is refused
     while a neutron-kog CRD is absent, or lacks the provider fields. Removing the order keeps the CRs and never deletes a
     network; taking an entry out lets its CRs go in two renders, with the configurations there until the last one is gone;
     a subnet made for another network id is replaced.
  7. THE INIT GUARDS RUN. The OVS agent init's uplink loop, extracted from the rendered script, runs against stand-ins for
     `ip` and `ovs-vsctl`: a missing uplink, one with the default route, one with an IPv4 address each exit 1 naming the
     interface and creating no bridge; an unaddressed one, a default route on another NIC (eth1 vs eth10), an IPv6-only
     one and a null uplink pass.
  8. MUTANTS. Each refusal's condition is turned off in a copy of the chart, each guard's in a copy of the rendered script,
     and the value mapping and the CR fields are broken in turn; every one must make a case above fail.

Fails when helm, bash, jq or PyYAML is missing, and when any part found nothing to check.
"""
import base64
import copy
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
sys.path.insert(0, os.path.join(ROOT, "hack"))
BP = os.path.join(ROOT, "blueprints")
UMBRELLA = os.path.join(BP, "openstack", "chart")
NEUTRON = os.path.join(BP, "neutron", "chart")
TOOLKIT = os.path.join(ROOT, "charts", "helm-toolkit")
CD = os.path.join(BP, "openstack", "compositiondefinition.yaml")
README = os.path.join(ROOT, "README.md")
INIT = "neutron-openvswitch-agent-init.sh"
for tool in ("helm", "bash", "jq"):
    if shutil.which(tool) is None:
        print("FAILED MEASUREMENT: %s not on PATH, so nothing was checked" % tool)
        sys.exit(2)
try:
    import umbrella_spec
except ImportError as e:
    print("FAILED MEASUREMENT: hack/umbrella_spec.py does not import: %s" % e)
    sys.exit(2)

fails = []
counts = {}
mutants = []   # (name, killed)
CRD_PREFIX = "network.openstack.krateo.io"
# The cluster-read cases part_cluster declares: a, b, c, d (4), e (3 deferrals), e2 (2 refusals), f, g (2), h (3 projections),
# i (2), j (2), k (2), l, m (2), n (4).
# The printed count must equal this, so a case dropped or a mutant run counted in cannot pass as coverage.
LIVE_CASES = 27


def fail(msg):
    fails.append(msg)


def count(k, n=1):
    counts[k] = counts.get(k, 0) + n


# ---------------------------------------------------------------------------------------------------------------- staging
def stage(chart, tmp, name, toolkit=False, edits=(), delete=()):
    """a copy of `chart` with CHART_VERSION stamped; `edits` are (file, old, new) with old occurring exactly once;
    returns None when an edit does not apply (the caller fails, never skips)"""
    w = os.path.join(tmp, name)
    shutil.copytree(chart, w)
    cy = os.path.join(w, "Chart.yaml")
    body = open(cy).read()
    open(cy, "w").write(body.replace("CHART_VERSION", "0.0.0-gate"))
    if toolkit:
        os.makedirs(os.path.join(w, "charts"), exist_ok=True)
        shutil.copytree(TOOLKIT, os.path.join(w, "charts", "helm-toolkit"))
    for rel in delete:
        os.unlink(os.path.join(w, rel))
    for rel, old, new in edits:
        p = os.path.join(w, rel)
        s = open(p).read()
        if s.count(old) != 1:
            return None
        open(p, "w").write(s.replace(old, new))
    return w


def helm(chart, values, release="gate", extra=()):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump(values or {}, f)
    try:
        r = subprocess.run(["helm", "template", release, chart, "--namespace", "openstack", "--kube-version", "1.36.0",
                            "-f", f.name, *extra], capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    return r.returncode, r.stdout, r.stderr


def docs_of(out):
    return [d for d in yaml.safe_load_all(out) if d]


def root_of(tmp, name, chart):
    """a repo-shaped root holding only the umbrella, for umbrella_spec"""
    r = os.path.join(tmp, name)
    os.makedirs(os.path.join(r, "blueprints", "openstack"))
    shutil.copytree(chart, os.path.join(r, "blueprints", "openstack", "chart"))
    return r


def specs(root, values):
    try:
        return umbrella_spec.specs(root, values)
    except umbrella_spec.SpecError as e:
        return {"__error__": str(e)}


NET = {"name": "public", "cidr": "203.0.113.0/24", "gateway": "203.0.113.1",
       "allocationPools": [{"start": "203.0.113.100", "end": "203.0.113.200"}]}
VLAN = {"name": "vlan100", "type": "vlan", "segmentationId": 100, "cidr": "198.51.100.0/24", "gateway": "198.51.100.1",
        "allocationPools": [{"start": "198.51.100.10", "end": "198.51.100.50"}]}
VALID = {"profile": "full", "kogCredentials": {"enabled": True},
         "external": {"uplinks": {"default": "eth1"}, "networks": [NET, VLAN]}}


def with_(base, **kw):
    v = copy.deepcopy(base)
    for k, val in kw.items():
        v[k] = val
    return v


def ext(**kw):
    v = copy.deepcopy(VALID)
    v["external"].update(kw)
    return v


# ---------------------------------------------------------------------------------------------------------------- 1. off
EXCISE_FROM = "{{- /* External networking (#307)"
EXCISE_TO = "{{- /* Deregistration (#444)"


def excised(tmp):
    comp = open(os.path.join(UMBRELLA, "templates", "compositions.yaml")).read()
    a, b = comp.find(EXCISE_FROM), comp.find(EXCISE_TO)
    if a < 0 or b < a:
        return None
    w = stage(UMBRELLA, tmp, "excised", delete=("templates/_external.tpl", "templates/external-networks.yaml"))
    open(os.path.join(w, "templates", "compositions.yaml"), "w").write(comp[:a] + comp[b:])
    return w


def part_off(tmp):
    base = excised(tmp)
    if base is None:
        fail("1: compositions.yaml has no `External networking (#307)` span before `Deregistration (#444)`, so nothing "
             "can be cut out to prove off is byte-identical")
        return
    real = stage(UMBRELLA, tmp, "real")
    off = {
        "absent": {},
        "null": {"external": None},
        "empty": {"external": {}},
        "empty values": {"external": {"uplinks": {}, "networks": [], "mtu": None}},
        "null values": {"external": {"uplinks": None, "networks": None}},
    }
    for prof in ("identity", "full"):
        for k, vals in off.items():
            v = dict(vals, profile=prof)
            rc1, o1, e1 = helm(real, v)
            rc2, o2, e2 = helm(base, v)
            if rc1 != 0 or rc2 != 0 or len(o1) < 1000:
                fail("1: the umbrella does not render (%s, %s): %s" % (prof, k, (e1 or e2).strip()[:200]))
            elif o1 != o2:
                fail("1: with external %s (%s) the umbrella's manifest differs from the copy with the feature cut out"
                     % (k, prof))
            count("off-render")
    rr, rb = root_of(tmp, "root-real", UMBRELLA), root_of(tmp, "root-base", base)
    for k, vals in off.items():
        v = dict(vals, profile="full")
        a, b = specs(rr, v), specs(rb, v)
        if "__error__" in a or "__error__" in b:
            fail("1: the spec probe does not render (%s): %s" % (k, (a.get("__error__") or b.get("__error__"))[:200]))
        elif a != b or len(a) < 30:
            fail("1: with external %s some component's spec differs from the copy with the feature cut out, or the "
                 "probe saw only %d components" % (k, len(a)))
        count("off-spec")
    on = specs(rr, ext(mtu=1400, uplinks={"default": "eth1"}))
    off_ = specs(rb, ext(mtu=1400, uplinks={"default": "eth1"}))
    if "__error__" in on or "__error__" in off_:
        fail("1: the spec probe does not render with external on")
    else:
        diff = sorted(k for k in on if on[k] != off_.get(k))
        if diff != ["neutron"]:
            fail("1: with external on, the components whose spec differs from the copy are %s, want exactly [neutron]" % diff)
        count("on-spec")


# ---------------------------------------------------------------------------------------------------------------- 2. mapping
def conf(spec, *path):
    cur = spec
    for p in ("conf",) + path:
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def part_mapping(rr, fails_prefix="2"):
    cases = {}
    def get(name, vals):
        s = specs(rr, vals)
        if "__error__" in s:
            fail("2: the spec probe does not render (%s): %s" % (name, s["__error__"][:200]))
            return None
        cases[name] = s["neutron"]
        return s["neutron"]

    n = get("default", {"profile": "full", "external": {"uplinks": {"default": "eth1"}}})
    if n is not None:
        if conf(n, "auto_bridge_add") != {"br-ex": "eth1"} or conf(n, "overrides") is not None:
            fail("2: uplinks.default alone must set conf.auto_bridge_add.br-ex and no override, got %s / %s"
                 % (conf(n, "auto_bridge_add"), conf(n, "overrides")))
    n = get("byLabel", {"profile": "full", "external": {"uplinks": {"byLabel": [
        {"key": "openstack-network-node", "value": "enabled", "interface": "eth2"}]}}})
    if n is not None:
        ov = (conf(n, "overrides") or {}).get("neutron_ovs-agent") or {}
        if ov.get("labels") != [{"label": {"key": "openstack-network-node", "values": ["enabled"]},
                                 "conf": {"auto_bridge_add": {"br-ex": "eth2"}}}] or "hosts" in ov \
                or conf(n, "auto_bridge_add") != {"br-ex": "null"}:
            fail("2: uplinks.byLabel alone must be one label override and no default, got %s" % json.dumps(conf(n, "overrides")))
    n = get("byHost", {"profile": "full", "external": {"uplinks": {"byHost": {"node-a": "eth3"}}}})
    if n is not None:
        ov = (conf(n, "overrides") or {}).get("neutron_ovs-agent") or {}
        if ov.get("hosts") != [{"name": "node-a", "conf": {"auto_bridge_add": {"br-ex": "eth3"}}}] or "labels" in ov \
                or conf(n, "auto_bridge_add") != {"br-ex": "null"}:
            fail("2: uplinks.byHost alone must be one host override, got %s" % json.dumps(conf(n, "overrides")))
    n = get("all", {"profile": "full", "external": {"mtu": 1400, "uplinks": {
        "default": "eth1", "byLabel": [{"key": "openstack-network-node", "value": "enabled", "interface": "eth2"}],
        "byHost": {"node-a": "eth3"}}, "networks": [NET, VLAN]}, "kogCredentials": {"enabled": True}})
    if n is not None:
        ov = (conf(n, "overrides") or {}).get("neutron_ovs-agent") or {}
        if conf(n, "auto_bridge_add") != {"br-ex": "eth1"} or len(ov.get("labels") or []) != 1 or len(ov.get("hosts") or []) != 1:
            fail("2: default + byLabel + byHost must give the default and one override of each, got %s" % json.dumps(conf(n)))
        ml2 = conf(n, "plugins", "ml2_conf", "ml2") or {}
        if ml2.get("physical_network_mtus") != "external:1400" or ml2.get("type_drivers") != "flat,vxlan,vlan" \
                or ml2.get("path_mtu") != 1500:
            fail("2: the ML2 values are %s; want physical_network_mtus external:1400, type_drivers flat,vxlan,vlan and "
                 "#433's path_mtu still 1500" % json.dumps(ml2))
        if conf(n, "plugins", "ml2_conf", "ml2_type_vlan") != {"network_vlan_ranges": "external"}:
            fail("2: a vlan network must put its physnet in ml2_type_vlan.network_vlan_ranges, got %s"
                 % json.dumps(conf(n, "plugins", "ml2_conf", "ml2_type_vlan")))
    n = get("flat", {"profile": "full", "kogCredentials": {"enabled": True},
                     "external": {"uplinks": {"default": "eth1"}, "networks": [NET]}})
    if n is not None:
        if "type_drivers" in (conf(n, "plugins", "ml2_conf", "ml2") or {}) or conf(n, "plugins", "ml2_conf", "ml2_type_vlan") is not None \
                or "physical_network_mtus" in (conf(n, "plugins", "ml2_conf", "ml2") or {}):
            fail("2: flat networks and no mtu must add no vlan driver and no physnet MTU")
    n = get("explicit", {"profile": "full", "external": {"uplinks": {"default": "eth1"}},
                         "componentValues": {"neutron": {"conf": {"auto_bridge_add": {"br-ex": "eth9"}}}}})
    if n is not None and conf(n, "auto_bridge_add") != {"br-ex": "eth9"}:
        fail("2: an explicit componentValues.neutron auto_bridge_add must win over uplinks.default, got %s" % conf(n, "auto_bridge_add"))
    count("map", 6)
    return cases


# ---------------------------------------------------------------------------------------------------------------- 3. chart
def render_neutron(w, spec, label):
    rc, out, err = helm(w, spec, "neutron-gate1234")
    if rc != 0:
        fail("3: neutron does not render (%s): %s" % (label, err.strip()[:200]))
        return None
    return docs_of(out)


def text_of(d, k):
    v = (d.get("data") or {}).get(k)
    if v is None:
        return ""
    return base64.b64decode(v).decode("utf-8", "replace") if d.get("kind") == "Secret" else str(v)


def ovs_agents(docs):
    """name -> (nodeSelectorTerms, auto_bridge_add of the Secret the DaemonSet mounts, ml2_conf.ini)"""
    secrets = {d["metadata"]["name"]: d for d in docs if d.get("kind") == "Secret"}
    out = {}
    for d in docs:
        if d.get("kind") != "DaemonSet" or not d["metadata"]["name"].startswith("neutron-ovs-agent"):
            continue
        spec = d["spec"]["template"]["spec"]
        terms = (((spec.get("affinity") or {}).get("nodeAffinity") or {}).get("requiredDuringSchedulingIgnoredDuringExecution")
                 or {}).get("nodeSelectorTerms")
        mounted = [v["secret"]["secretName"] for v in spec["volumes"] if v["name"] == "neutron-etc"]
        sec = secrets.get(mounted[0]) if mounted else None
        out[d["metadata"]["name"]] = (terms, text_of(sec, "auto_bridge_add") if sec else None,
                                      text_of(sec, "ml2_conf.ini") if sec else "", mounted)
    return out


def part_chart(cases, tmp):
    w = stage(NEUTRON, tmp, "neutron", toolkit=True)
    d = render_neutron(w, cases["all"], "all") if "all" in cases else None
    if d is not None:
        agents = ovs_agents(d)
        if len(agents) != 3:
            fail("3: default + byLabel + byHost must render 3 OVS agent DaemonSets, got %s" % sorted(agents))
        by = {}
        for name, (terms, abadd, ml2, mounted) in agents.items():
            kind = "host" if "-node-a-" in name else "label" if "openstack-network-node" in name else "default" if "-default-" in name else "?"
            by[kind] = (terms, abadd, ml2, mounted, name)
        want = {"host": '{"br-ex":"eth3"}', "label": '{"br-ex":"eth2"}', "default": '{"br-ex":"eth1"}'}
        for kind, ab in want.items():
            if kind not in by:
                fail("3: no %s OVS agent DaemonSet among %s" % (kind, sorted(agents)))
                continue
            terms, abadd, ml2, mounted, name = by[kind]
            if abadd != ab:
                fail("3: the %s OVS agent (%s) mounts a Secret whose auto_bridge_add is %s, want %s" % (kind, name, abadd, ab))
            if mounted != [name]:
                fail("3: the %s OVS agent mounts %s, want a Secret named after itself (its own override's)" % (kind, mounted))
            for want_line in ("physical_network_mtus = external:1400", "type_drivers = flat,vxlan,vlan", "network_vlan_ranges = external"):
                if want_line not in ml2:
                    fail("3: the %s OVS agent's ml2_conf.ini lacks `%s`" % (kind, want_line))
            exprs = [sorted((e["key"], e["operator"], tuple(e["values"])) for e in t["matchExpressions"]) for t in (terms or [])]
            host = ("kubernetes.io/hostname", "NotIn", ("node-a",))
            lab = ("openstack-network-node", "enabled")
            if kind == "host" and exprs != [[("kubernetes.io/hostname", "In", ("node-a",))]]:
                fail("3: the host OVS agent must select exactly node-a: %s" % exprs)
            if kind == "label" and exprs != [sorted([("openstack-network-node", "In", ("enabled",)), host])]:
                fail("3: the label OVS agent must select the label and exclude the named host: %s" % exprs)
            if kind == "default" and exprs != [sorted([("openstack-network-node", "NotIn", ("enabled",)), host])]:
                fail("3: the default OVS agent must exclude the label's nodes and the named host: %s" % exprs)
        count("ds", 3)
        sel = {x["metadata"]["name"]: x["spec"]["template"]["spec"].get("nodeSelector") for x in d if x.get("kind") in ("DaemonSet", "Deployment", "StatefulSet")}
        for ds in ("neutron-l3-agent-default", "neutron-dhcp-agent-default", "neutron-metadata-agent-default",
                   "neutron-netns-cleanup-cron-default"):
            if sel.get(ds) != {"openstack-network-node": "enabled"}:
                fail("3: %s selects %s, want openstack-network-node=enabled" % (ds, sel.get(ds)))
        for other, label in (("neutron-server", "openstack-control-plane"), ("neutron-rpc-server", "openstack-control-plane")):
            if sel.get(other) != {label: "enabled"}:
                fail("3: %s selects %s, want %s=enabled (only the agents move)" % (other, sel.get(other), label))
        count("labels", 6)
    # default only: one DaemonSet, the default's Secret carries the NIC
    if "default" in cases:
        d1 = render_neutron(w, cases["default"], "default")
        if d1 is not None:
            a = ovs_agents(d1)
            if list(a) != ["neutron-ovs-agent-default"] or a["neutron-ovs-agent-default"][1] != '{"br-ex":"eth1"}':
                fail("3: uplinks.default alone must render one OVS agent, neutron-ovs-agent-default, with br-ex on eth1; got %s"
                     % {k: v[1] for k, v in a.items()})
            count("ds")
    if "byLabel" in cases:
        d2 = render_neutron(w, cases["byLabel"], "byLabel")
        if d2 is not None:
            a = ovs_agents(d2)
            nulls = [k for k, v in a.items() if v[1] == '{"br-ex":"null"}']
            if len(a) != 2 or len(nulls) != 1 or "-default-" not in nulls[0]:
                fail("3: byLabel alone must leave the default OVS agent a br-ex with no uplink (null) and add one for the label; got %s"
                     % {k: v[1] for k, v in a.items()})
            count("ds")
    return w


# ---------------------------------------------------------------------------------------------------------------- 4. refusals
def case(f):
    v = copy.deepcopy(VALID)
    f(v)
    return v


def _net(v, i=0):
    return v["external"]["networks"][i]


REFUSALS = (
    # id, the values that violate exactly that rule, the words the message must carry
    ("selection", lambda v: v.update(profile="identity"), ("neutron is not selected",)),
    ("credentials", lambda v: v.update(kogCredentials={"enabled": False}), ("kogCredentials.enabled",)),
    ("no-uplink", lambda v: v["external"].update(uplinks={}), ("external.uplinks",)),
    ("duplicate", lambda v: _net(v, 1).update(name="public"), ("external.networks[1].name", "unique")),
    ("physnet", lambda v: _net(v).update(physnet="other"), ("external.networks[0].physnet", "other")),
    ("type-vlan", lambda v: _net(v, 1).pop("segmentationId"), ("external.networks[1].segmentationId", "required")),
    ("type-flat", lambda v: _net(v).update(segmentationId=200), ("external.networks[0].segmentationId", "flat")),
    ("cidr", lambda v: _net(v).update(cidr="999.1.1.0/24"), ("external.networks[0].cidr",)),
    ("gateway-cidr", lambda v: _net(v).update(gateway="198.51.100.1"), ("external.networks[0].gateway", "cidr")),
    ("pool-order", lambda v: _net(v).update(allocationPools=[{"start": "203.0.113.200", "end": "203.0.113.100"}]),
     ("external.networks[0].allocationPools[0]", "start <= end")),
    ("pool-cidr", lambda v: _net(v).update(allocationPools=[{"start": "203.0.113.250", "end": "203.0.114.5"}]),
     ("external.networks[0].allocationPools[0]", "outside")),
    ("gateway-pool", lambda v: _net(v).update(gateway="203.0.113.150"),
     ("external.networks[0].gateway", "203.0.113.150", "allocationPools[0]")),
    ("pool-overlap", lambda v: _net(v).update(allocationPools=[{"start": "203.0.113.100", "end": "203.0.113.150"},
                                                              {"start": "203.0.113.140", "end": "203.0.113.200"}]),
     ("external.networks[0].allocationPools[1]", "overlaps", "allocationPools[0]")),
)


def part_refusals(real):
    rc, out, err = helm(real, VALID)
    if rc != 0:
        fail("4: the valid configuration does not render: %s" % err.strip()[:300])
    count("refusal", 1)
    for rid, mut, words in REFUSALS:
        rc, out, err = helm(real, case(mut))
        if rc == 0:
            fail("4: refusal %s: the violating configuration RENDERED" % rid)
        else:
            missing = [w for w in words if w not in err]
            if missing:
                fail("4: refusal %s fails without saying %s: %s" % (rid, missing, " ".join(err.split())[:300]))
        count("refusal")
    # the schema's own bounds, so a bad value never reaches the template
    for name, v in (("type gre", case(lambda v: _net(v).update(type="gre"))),
                    ("segment 4095", case(lambda v: _net(v, 1).update(segmentationId=4095))),
                    ("uplink name too long", case(lambda v: v["external"].update(uplinks={"default": "a" * 16}))),
                    ("name with a capital", case(lambda v: _net(v).update(name="Public"))),
                    ("no gateway", case(lambda v: _net(v).pop("gateway"))),
                    ("no pools", case(lambda v: _net(v).update(allocationPools=[])))):
        rc, out, err = helm(real, v)
        if rc == 0:
            fail("4: the schema accepts %s" % name)
        count("schema")


# ---------------------------------------------------------------------------------------------------------------- 5. CRs
def readme_example():
    t = open(README).read()
    i = t.find("### External networks")
    j = t.find("```yaml\n", i) if i >= 0 else -1
    k = t.find("```", j + 8) if j >= 0 else -1
    if min(i, j, k) < 0:
        return None
    return yaml.safe_load(t[j + 8:k])


def part_crs(real):
    ex = readme_example()
    if not ex or "spec" not in ex:
        fail("5: the README's `External networks` section has no YAML block holding a `spec`")
        return None
    v = dict(ex["spec"], profile="full")
    rc, out, err = helm(real, v)
    if rc != 0:
        fail("5: the README's example does not render: %s" % err.strip()[:300])
        return None
    docs = docs_of(out)
    kinds = {}
    for d in docs:
        kinds.setdefault(d["kind"], []).append(d)
    nets = {d["metadata"]["name"]: d for d in kinds.get("NeutronNetwork", [])}
    subs = {d["metadata"]["name"]: d for d in kinds.get("NeutronSubnet", [])}
    want = ex["spec"]["external"]["networks"]
    if sorted(nets) != sorted("external-" + n["name"] for n in want) or sorted(subs) != sorted(nets):
        fail("5: the README's example renders NeutronNetworks %s and NeutronSubnets %s, want one of each per network, named "
             "external-<name>" % (sorted(nets), sorted(subs)))
    cfgs = {(d["kind"], d["metadata"]["name"]): d for d in docs if d["kind"] in ("NeutronNetworkConfiguration", "NeutronSubnetConfiguration")}
    secrets = {d["metadata"]["name"]: d for d in kinds.get("Secret", [])}
    for n in want:
        cr = "external-" + n["name"]
        net, sub = nets.get(cr), subs.get(cr)
        if not net or not sub:
            continue
        for d in (net, sub):
            if d["apiVersion"] != CRD_PREFIX + "/v2-0" or d["metadata"].get("namespace") != "openstack":
                fail("5: %s %s is %s in %s, want %s/v2-0 in the release namespace" % (d["kind"], cr, d["apiVersion"],
                                                                                    d["metadata"].get("namespace"), CRD_PREFIX))
        nspec = net["spec"]["network"]
        exp = {"name": n["name"], "admin_state_up": True, "router:external": True,
               "provider:network_type": n.get("type", "flat"), "provider:physical_network": n.get("physnet", "external")}
        if n.get("segmentationId"):
            exp["provider:segmentation_id"] = n["segmentationId"]
        if nspec != exp:
            fail("5: %s's network spec is %s, want %s (a flat network carries no provider:segmentation_id)" % (cr, nspec, exp))
        sspec = sub["spec"]["subnet"]
        exp = {"name": n["name"], "cidr": n["cidr"], "ip_version": 4, "gateway_ip": n["gateway"], "enable_dhcp": False,
               "allocation_pools": [{"start": p["start"], "end": p["end"]} for p in n["allocationPools"]]}
        got = {k: x for k, x in sspec.items() if k != "network_id"}
        if got != exp:
            fail("5: %s's subnet spec is %s, want %s" % (cr, got, exp))
        if not str(sspec.get("network_id", "")).startswith("<id of NeutronNetwork %s>" % cr):
            fail("5: offline, %s's network_id is %r, want the placeholder naming its NeutronNetwork" % (cr, sspec.get("network_id")))
        for d, ck in ((net, "NeutronNetworkConfiguration"), (sub, "NeutronSubnetConfiguration")):
            ref = d["spec"]["configurationRef"]
            c = cfgs.get((ck, ref["name"]))
            if not c or ref["namespace"] != "openstack":
                fail("5: %s %s's configurationRef %s names no %s in the release namespace" % (d["kind"], cr, ref, ck))
                continue
            tr = c["spec"]["authentication"]["bearer"]["tokenRef"]
            s = secrets.get(tr["name"])
            if not s or tr["namespace"] != "openstack" or tr["key"] not in (s.get("stringData") or s.get("data") or {}):
                fail("5: %s's tokenRef %s names no Secret key this render holds" % (ck, tr))
        count("cr")
    if not nets:
        fail("5: the README's example renders no NeutronNetwork")
    return docs


# ---------------------------------------------------------------------------------------------------------------- 6. cluster
LIVE = 'lookup "apiextensions.k8s.io/v1" "CustomResourceDefinition" "" "compositiondefinitions.core.krateo.io"'
NETLK = 'lookup "network.openstack.krateo.io/v2-0" "NeutronNetwork" $ns $n.crName'
SUBLK = 'lookup "network.openstack.krateo.io/v2-0" "NeutronSubnet" $ns $n.crName'
CRDLK = 'lookup "apiextensions.k8s.io/v1" "CustomResourceDefinition" "" $crd)'
CRDLK2 = 'lookup "apiextensions.k8s.io/v1" "CustomResourceDefinition" "" $crdName'
LISTLK = {k: 'lookup "network.openstack.krateo.io/v2-0" "%s" $ns "")' % k for k in ("NeutronNetwork", "NeutronSubnet")}
LIVE_STUB = '(ternary (dict "kind" "x") (dict) (eq (toString ($top.Values.gateLive | default dict).live) "true"))'
LIVE_STUB2 = LIVE_STUB.replace("$top.Values", "$.Values")


def stub_reads(tmp, name, edit=None):
    ext_tpl = open(os.path.join(UMBRELLA, "templates", "_external.tpl")).read()
    ext_yaml = open(os.path.join(UMBRELLA, "templates", "external-networks.yaml")).read()
    if edit:
        if ext_yaml.count(edit[0]) + ext_tpl.count(edit[0]) != 1:
            return None
        ext_yaml, ext_tpl = ext_yaml.replace(edit[0], edit[1]), ext_tpl.replace(edit[0], edit[1])
    for needle, text in ((LIVE, ext_tpl), (NETLK, ext_tpl), (SUBLK, ext_tpl), (LIVE, ext_yaml), (CRDLK, ext_yaml), (CRDLK2, ext_yaml),
                         *((x, ext_yaml) for x in LISTLK.values())):
        if text.count(needle) != 1:
            return None
    ext_tpl = ext_tpl.replace(LIVE, LIVE_STUB)
    ext_tpl = ext_tpl.replace(NETLK, '(index (($top.Values.gateLive | default dict).networks | default dict) $n.crName | default dict)')
    ext_tpl = ext_tpl.replace(SUBLK, '(index (($top.Values.gateLive | default dict).subnets | default dict) $n.crName | default dict)')
    ext_yaml = ext_yaml.replace(LIVE, LIVE_STUB2)
    ext_yaml = ext_yaml.replace(CRDLK, 'index (($.Values.gateLive | default dict).crds | default dict) $crd | default dict)')
    ext_yaml = ext_yaml.replace(CRDLK2, '(index (($.Values.gateLive | default dict).crds | default dict) $crdName | default dict)')
    for k, needle in LISTLK.items():
        ext_yaml = ext_yaml.replace(needle, '(dict "items" (index (($.Values.gateLive | default dict).all | default dict) "%s")))' % k)
    w = stage(UMBRELLA, tmp, name)
    open(os.path.join(w, "templates", "_external.tpl"), "w").write(ext_tpl)
    open(os.path.join(w, "templates", "external-networks.yaml"), "w").write(ext_yaml)
    return w


def crd(name, fields=None, version="v2-0"):
    spec_key = "network" if name.startswith("neutronnetworks") else "subnet"
    props = {f: {"type": "string"} for f in (fields or [])}
    return {"spec": {"versions": [{"name": version, "schema": {"openAPIV3Schema": {"properties": {"spec": {"properties": {
        spec_key: {"properties": props}}}}}}}]}}


NET_FIELDS = ["router:external", "provider:network_type", "provider:physical_network", "provider:segmentation_id", "name"]
SUB_FIELDS = ["gateway_ip", "allocation_pools", "cidr", "network_id"]


def crds(net_fields=NET_FIELDS, sub_fields=SUB_FIELDS, drop=()):
    c = {"neutronnetworks." + CRD_PREFIX: crd("neutronnetworks", net_fields),
         "neutronsubnets." + CRD_PREFIX: crd("neutronsubnets", sub_fields),
         "neutronnetworkconfigurations." + CRD_PREFIX: {"spec": {"versions": []}},
         "neutronsubnetconfigurations." + CRD_PREFIX: {"spec": {"versions": []}}}
    for d in drop:
        c.pop(d + "." + CRD_PREFIX)
    return c


def part_cluster(tmp, edit=None, name="stubbed"):
    w = stub_reads(tmp, name, edit)
    if w is None:
        fail("6: templates/_external.tpl and external-networks.yaml no longer read exactly the CRDs and the two CRs by the "
             "expected names; the stand-ins this check uses would test nothing")
        return
    base = copy.deepcopy(VALID)
    base["external"]["networks"] = [NET]

    def run(live=True, networks=None, subnets=None, c=None, vals=None, all_=()):
        v = copy.deepcopy(vals or base)
        v["gateLive"] = {"live": live, "networks": networks or {}, "subnets": subnets or {}, "crds": c if c is not None else crds(),
                         "all": {k: [o for o in all_ if o["kind"] == k] for k in ("NeutronNetwork", "NeutronSubnet")}}
        rc, out, err = helm(w, v)
        return rc, (docs_of(out) if rc == 0 else []), err

    def kinds(docs, kind):
        return {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}

    # a. the network has no id yet: the subnet waits, and the pending ConfigMap says so
    rc, docs, err = run(networks={"external-public": {"status": {}}})
    if rc != 0:
        fail("6a: render with a network that has no id yet: %s" % err.strip()[:200])
    else:
        cm = kinds(docs, "ConfigMap").get("openstack-external-networks-pending")
        if kinds(docs, "NeutronSubnet") or not cm or cm["data"]["pending"] != "external-public" or cm["data"]["count"] != "1":
            fail("6a: while its network has no id the subnet must be absent and listed in openstack-external-networks-pending")
        if "external-public" not in kinds(docs, "NeutronNetwork"):
            fail("6a: the NeutronNetwork must be emitted while its subnet waits")
    count("live")
    # b. the network has an id
    rc, docs, err = run(networks={"external-public": {"status": {"network": {"id": "net-uuid-1"}}}})
    if rc != 0:
        fail("6b: render with a network that has an id: %s" % err.strip()[:200])
    else:
        s = kinds(docs, "NeutronSubnet").get("external-public")
        if not s or s["spec"]["subnet"]["network_id"] != "net-uuid-1" or "openstack-external-networks-pending" in kinds(docs, "ConfigMap"):
            fail("6b: with its network's id the subnet must be emitted with it and nothing pending")
    count("live")
    # c. a render that cannot read the network keeps the id the live subnet was created with
    rc, docs, err = run(subnets={"external-public": {"spec": {"subnet": {"network_id": "net-uuid-1"}}}})
    if rc != 0:
        fail("6c: render with a live subnet and an unreadable network: %s" % err.strip()[:200])
    else:
        s = kinds(docs, "NeutronSubnet").get("external-public")
        if not s or s["spec"]["subnet"]["network_id"] != "net-uuid-1":
            fail("6c: a live subnet must keep its network id when the network cannot be read: a release that stops rendering "
                 "an object deletes it")
    count("live")
    # d. never a placeholder id on a cluster; no id and no live subnet means pending
    rc, docs, err = run()
    if rc != 0 or kinds(docs, "NeutronSubnet") or "<id of" in json.dumps(docs):
        fail("6d: on a cluster with no network yet, no subnet and no placeholder id may be emitted")
    count("live")
    # e. a CRD absent DEFERS: neutron-kog needs the openstack-kog-clouds Secret this same install creates, so a refusal
    #    would make the one-spec install impossible. Nothing of neutron-kog's is emitted, every network is listed with the
    #    reason, and the render succeeds so everything else installs.
    two = copy.deepcopy(base)
    two["external"]["networks"] = [NET, VLAN]
    for label, cc in (("no CRD at all", {}), ("one CRD absent", crds(drop=("neutronsubnets",))),
                      ("a configuration CRD absent", crds(drop=("neutronnetworkconfigurations",)))):
        rc, docs, err = run(c=cc, vals=two)
        if rc != 0:
            fail("6e: %s on a cluster must DEFER, not refuse: %s" % (label, " ".join(err.split())[:200]))
            count("live")
            continue
        cm = kinds(docs, "ConfigMap").get("openstack-external-networks-pending")
        if any(d["kind"].startswith("Neutron") for d in docs) or "openstack-external-networks-token" in kinds(docs, "Secret"):
            fail("6e: %s: nothing of neutron-kog's may be emitted while its CRDs are absent" % label)
        if not cm or cm["data"].get("pending") != "external-public external-vlan100" or cm["data"].get("count") != "2" \
                or cm["data"].get("reason") != "waiting for neutron-kog's CRDs":
            fail("6e: %s: openstack-external-networks-pending must list every network with the reason "
                 "\"waiting for neutron-kog's CRDs\", got %s" % (label, cm and cm["data"]))
        if len(docs) < 5:
            fail("6e: %s: the rest of the install must still render" % label)
        count("live")
    # e2. CRDs present but from before the provider fields: a genuinely wrong state, REFUSED naming the field
    for label, cc, words in (("no provider fields", crds(net_fields=["name"]), ("router:external", "provider:network_type", "neutronnetworks.")),
                             ("no pools", crds(sub_fields=["cidr"]), ("allocation_pools", "gateway_ip", "neutronsubnets."))):
        rc, docs, err = run(c=cc)
        if rc == 0:
            fail("6e: %s on a cluster: the render was not refused" % label)
        else:
            m = [x for x in words if x not in err]
            if m:
                fail("6e: %s on a cluster: the refusal does not say %s: %s" % (label, m, " ".join(err.split())[:300]))
        count("live")
    # f. the same CRDs offline are not read
    rc, docs, err = run(live=False, c={})
    if rc != 0 or not kinds(docs, "NeutronSubnet"):
        fail("6f: offline (no cluster) the CRDs must not be required and the subnet must render: %s" % err.strip()[:200])
    count("live")
    # g. off reads nothing: external off on a cluster renders without the CRDs
    rc, docs, err = run(vals={"profile": "full"}, c={})
    if rc != 0 or any(d["kind"].startswith("Neutron") for d in docs):
        fail("6g: external off on a cluster must not read or render anything of neutron-kog's: %s" % err.strip()[:200])
    count("live")
    # h. the health projection reads the pending ConfigMap
    cd = yaml.safe_load(open(CD))
    ent = [e for e in cd["spec"]["statusDataTemplate"] if e.get("forPath") == "health"]
    if len(ent) != 1:
        fail("6h: compositiondefinition.yaml must have exactly one `health` statusDataTemplate entry")
        return
    expr = ent[0]["expression"].strip()
    expr = expr[2:-1] if expr.startswith("${") and expr.endswith("}") else expr
    for name, want_not_ready in (("openstack-external-networks-pending", True), ("openstack-install-pending", True),
                                 ("something-else", False)):
        r = subprocess.run(["jq", "-c", expr], input=json.dumps({"status": {"managed": [{"resource": "configmaps", "name": name}]}}),
                           capture_output=True, text=True)
        try:
            got = json.loads(r.stdout)
        except ValueError:
            got = None
        ok = (isinstance(got, dict) and got.get("ready") is False and got.get("reason") == "Creating") if want_not_ready else got == {}
        if not ok:
            fail("6h: with ConfigMap %s in status.managed the health projection is %r" % (name, r.stdout.strip() or r.stderr.strip()))
        count("live")
    part_keep(run, kinds, base)


KEEP = {"helm.sh/resource-policy": "keep", "krateo.io/deletion-policy": "orphan"}
LET_GO = {"helm.sh/resource-policy": "delete", "krateo.io/deletion-policy": "delete"}
CONFS = ("NeutronNetworkConfiguration", "NeutronSubnetConfiguration")


def live_cr(kind, name, annotations=KEEP, network_id="net-uuid-1", deleting=False, label="openstack-external-networks"):
    """a CR as the API server holds it"""
    spec = {"network": {"name": name, "router:external": True, "provider:network_type": "vlan", "provider:physical_network": "external",
                        "provider:segmentation_id": 100}} if kind == "NeutronNetwork" else \
        {"subnet": {"name": name, "network_id": network_id, "cidr": "198.51.100.0/24", "ip_version": 4}}
    spec["configurationRef"] = {"name": "openstack-external-networks", "namespace": "openstack"}
    m = {"name": "external-" + name, "namespace": "openstack", "labels": {"app.kubernetes.io/part-of": label}, "annotations": dict(annotations)}
    if deleting:
        m["deletionTimestamp"] = "2027-01-01T00:00:00Z"
    return {"kind": kind, "metadata": m, "spec": spec}


def part_keep(run, kinds, base):
    """what happens to the CRs, and so to the networks, when the order or an entry goes"""
    both = ("NeutronNetwork", "NeutronSubnet")
    status = {"external-public": {"status": {"network": {"id": "net-uuid-1"}}}}
    empty = copy.deepcopy(base)
    empty["external"]["networks"] = []

    def notes(docs, name):
        return [(kinds(docs, k).get(name) or {"metadata": {}})["metadata"].get("annotations") for k in both]

    def confs(docs):
        return all(kinds(docs, k) for k in CONFS) and "openstack-external-networks-token" in kinds(docs, "Secret")

    # i. a declared network's CRs outlive the release, also when an earlier render had let them go
    for label, ann in (("a first install", None), ("an entry that came back", LET_GO)):
        rc, docs, err = run(networks=status, all_=[live_cr(k, "public", ann) for k in both] if ann else ())
        if rc != 0 or notes(docs, "external-public") != [KEEP, KEEP]:
            fail("6i: %s: a declared network's CRs must carry %s, got %s %s" % (label, KEEP, rc == 0 and notes(docs, "external-public"), err.strip()[:200]))
        count("live")
    # j. the first render after an entry is gone writes its CRs once more, unchanged but for the policies
    gone = [live_cr(k, "vlan100") for k in both]
    for label, v in (("one of two entries", base), ("the last entry", empty)):
        rc, docs, err = run(networks=status, all_=gone, vals=v)
        got = [kinds(docs, k).get("external-vlan100") for k in both]
        if rc != 0 or notes(docs, "external-vlan100") != [LET_GO, LET_GO] or [g["spec"] for g in got] != [g["spec"] for g in gone]:
            fail("6j: %s gone: its CRs must be written once more with %s and the spec they have, got %s %s" % (label, LET_GO, got, err.strip()[:200]))
        if not confs(docs):
            fail("6j: %s gone: the configurations must stay, the controller needs them for the deletion" % label)
        count("live")
    # k. the second render leaves them out, and the configurations stay for the deletion that runs then
    for label, objs in (("let go", [live_cr(k, "vlan100", LET_GO) for k in both]),
                        ("in deletion", [live_cr(k, "vlan100", KEEP, deleting=True) for k in both])):
        rc, docs, err = run(all_=objs, vals=empty)
        if rc != 0 or any(kinds(docs, k) for k in both) or not confs(docs):
            fail("6k: CRs already %s: they must be left out and the configurations stay, got %s %s" % (
                label, [d["kind"] for d in docs if d["kind"].startswith("Neutron")], err.strip()[:200]))
        count("live")
    # l. nothing left: nothing rendered
    rc, docs, err = run(vals=empty)
    if rc != 0 or any(d["kind"].startswith("Neutron") for d in docs) or "openstack-external-networks-token" in kinds(docs, "Secret"):
        fail("6l: with no network and no CR left nothing of neutron-kog's may be rendered %s" % err.strip()[:200])
    count("live")
    # m. an order that could not delete a network lets none go
    for label, v in (("neutron not selected", {"profile": "identity", "kogCredentials": {"enabled": True}}), ("no kogCredentials", {"profile": "full"})):
        rc, docs, err = run(all_=gone, vals=v)
        if rc != 0 or any(d["kind"].startswith("Neutron") for d in docs):
            fail("6m: %s: kept CRs must not be touched %s" % (label, err.strip()[:200]))
        count("live")
    # n. somebody else's CR is never written; a subnet made for another network is let go, waits, and comes back
    rc, docs, err = run(networks=status, all_=[live_cr(k, "theirs", {}, label="other") for k in both])
    if rc != 0 or "external-theirs" in json.dumps(docs):
        fail("6n: a CR without this feature's label was rendered %s" % err.strip()[:200])
    count("live")
    for label, sub, want in (("the old subnet", live_cr("NeutronSubnet", "public", KEEP, "net-uuid-0"), LET_GO),
                             ("the old subnet, let go", live_cr("NeutronSubnet", "public", LET_GO, "net-uuid-0"), None),
                             ("no subnet", None, KEEP)):
        rc, docs, err = run(networks=status, subnets={"external-public": sub} if sub else None,
                            all_=[live_cr("NeutronNetwork", "public")] + ([sub] if sub else []))
        got = kinds(docs, "NeutronSubnet").get("external-public")
        pend = "openstack-external-networks-pending" in kinds(docs, "ConfigMap")
        ok = rc == 0 and (got is None if want is None else got and got["metadata"]["annotations"] == want) and pend == (want != KEEP)
        if ok and want == KEEP:
            ok = got["spec"]["subnet"]["network_id"] == "net-uuid-1"
        if ok and want == LET_GO:
            ok = got["spec"]["subnet"]["network_id"] == "net-uuid-0"
        if not ok:
            fail("6n: the network was made again, %s: got %s, pending %s %s" % (label, got, pend, err.strip()[:200]))
        count("live")


# ---------------------------------------------------------------------------------------------------------------- 7. init
def fn_of(script, name):
    m = re.search(r"^function %s \{\n.*?^\}\n" % re.escape(name), script, re.M | re.S)
    return m.group(0) if m else None


def loop_of(script):
    a = script.find("# handle any bridge mappings")
    b = script.find('\ntunnel_types="', a)
    return script[a:b] if a >= 0 and b > a else None


IP_STUB = r'''#!/bin/bash
# a stand-in for ip(8): FAKE_LINKS (existing interfaces), FAKE_DEFAULT_DEV, FAKE_ADDR_<iface> (an IPv4 address),
# FAKE_ADDR6_<iface> (an IPv6 one). Everything it is asked is logged.
echo "ip $*" >> "$FAKE_LOG"
var() { echo "$1_${2//[^A-Za-z0-9]/_}"; }
case "$*" in
  "link show "*) for l in $FAKE_LINKS; do [ "$l" = "$3" ] && exit 0; done; exit 1 ;;
  "-4 -o route show default") [ -n "$FAKE_DEFAULT_DEV" ] && echo "default via 10.0.0.1 dev $FAKE_DEFAULT_DEV proto dhcp src 10.0.0.5 metric 100"; exit 0 ;;
  "-4 -o addr show dev "*|"-4 -o addr s "*)
    i=${@: -1}; v=$(var FAKE_ADDR "$i"); [ -n "${!v}" ] && echo "3: $i    inet ${!v} brd 255.255.255.255 scope global $i\       valid_lft forever preferred_lft forever"; exit 0 ;;
  *) exit 0 ;;
esac
'''
OVS_STUB = '#!/bin/bash\necho "ovs-vsctl $*" >> "$FAKE_LOG"\nexit 0\n'


def run_init(script_parts, tmp, bridges, env, tag):
    d = os.path.join(tmp, "init-" + tag)
    os.makedirs(os.path.join(d, "bin"))
    for n, body in (("ip", IP_STUB), ("ovs-vsctl", OVS_STUB)):
        p = os.path.join(d, "bin", n)
        open(p, "w").write(body)
        os.chmod(p, 0o755)
    ab = os.path.join(d, "auto_bridge_add")
    open(ab, "w").write(json.dumps(bridges, separators=(",", ":")))
    log = os.path.join(d, "log")
    open(log, "w").close()
    prog = "set -e\nOVS_SOCKET=/run/openvswitch/db.sock\nDPDK_ENABLED=false\n" + "\n".join(script_parts[:-1]) + "\n" + \
        script_parts[-1].replace("/tmp/auto_bridge_add", ab) + "\n"
    open(os.path.join(d, "run.sh"), "w").write(prog)
    e = {"PATH": os.path.join(d, "bin") + ":/usr/bin:/bin", "FAKE_LOG": log}
    e.update(env)
    r = subprocess.run(["bash", os.path.join(d, "run.sh")], env=e, capture_output=True, text=True)
    return r.returncode, " ".join((r.stdout + r.stderr).split()), open(log).read()


INIT_CASES = (
    # tag, bridges, env, want rc, words in the output, ovs-vsctl called
    ("ok", {"br-ex": "eth1"}, {"FAKE_LINKS": "eth0 eth1", "FAKE_DEFAULT_DEV": "eth0", "FAKE_ADDR_eth0": "10.0.0.5/24"}, 0, ("uplink eth1", "ok"), True),
    ("missing", {"br-ex": "eth1"}, {"FAKE_LINKS": "eth0", "FAKE_DEFAULT_DEV": "eth0"}, 1, ("eth1", "does not exist", "external.uplinks"), False),
    ("default-route", {"br-ex": "eth1"}, {"FAKE_LINKS": "eth0 eth1", "FAKE_DEFAULT_DEV": "eth1"}, 1, ("eth1", "default route", "external.uplinks"), False),
    ("ipv4", {"br-ex": "eth1"}, {"FAKE_LINKS": "eth0 eth1", "FAKE_DEFAULT_DEV": "eth0", "FAKE_ADDR_eth1": "192.0.2.5/24"}, 1, ("eth1", "IPv4 address", "192.0.2.5/24", "external.uplinks"), False),
    ("prefix-name", {"br-ex": "eth1"}, {"FAKE_LINKS": "eth0 eth1 eth10", "FAKE_DEFAULT_DEV": "eth10"}, 0, ("uplink eth1", "ok"), True),
    ("ipv6-only", {"br-ex": "eth1"}, {"FAKE_LINKS": "eth1", "FAKE_ADDR6_eth1": "2001:db8::5/64"}, 0, ("ok",), True),
    ("null", {"br-ex": None}, {"FAKE_LINKS": "eth0"}, 0, (), True),
    ("second-bad", {"br-ex": "eth1", "br-ex2": "eth2"}, {"FAKE_LINKS": "eth1 eth2", "FAKE_ADDR_eth2": "192.0.2.9/24"}, 1, ("eth2", "IPv4 address"), None),
)


def check_init_cases(parts, tmp, label):
    """returns the list of failing case tags"""
    bad = []
    for tag, bridges, env, want_rc, words, ovs in INIT_CASES:
        rc, out, log = run_init(parts, tmp, bridges, env, "%s-%s" % (label, tag))
        ok = rc == want_rc and all(w in out for w in words)
        if ovs is True:
            ok = ok and "add-br br-ex" in log
        elif ovs is False:
            ok = ok and "ovs-vsctl" not in log
        elif ovs is None:
            ok = ok and "add-br br-ex" in log and "br-ex2" not in log
        if not ok:
            bad.append((tag, rc, out[:200]))
        # a refused uplink is not touched
        if want_rc == 1 and re.search(r"ovs-vsctl .*add-port br-ex2? eth", log) and tag != "second-bad":
            bad.append((tag + "+port", rc, "add-port after a refusal"))
    return bad


def init_parts(script):
    fns = [fn_of(script, n) for n in ("get_ip_address_from_interface", "get_ip_prefix_from_interface", "migrate_ip_from_nic", "check_uplink")]
    loop = loop_of(script)
    if not all(fns) or not loop:
        return None
    return fns + [loop]


def part_init(w, spec, tmp):
    d = render_neutron(w, spec, "init")
    if d is None:
        return None
    script = ""
    for x in d:
        if x.get("kind") in ("ConfigMap", "Secret") and text_of(x, INIT):
            script = text_of(x, INIT)
            break
    parts = init_parts(script)
    if not parts:
        fail("7: the rendered OVS agent init has no check_uplink, no helper it needs, or no `handle any bridge mappings` loop")
        return None
    bad = check_init_cases(parts, tmp, "real")
    for tag, rc, out in bad:
        fail("7: the init's uplink loop, case %s: exit %s: %s" % (tag, rc, out))
    count("init", len(INIT_CASES))
    if "check_uplink \"$bridge\" \"$iface\" || exit 1" not in parts[-1]:
        fail("7: the uplink loop never calls check_uplink before it creates the bridge")
    return script, parts


INIT_MUTANTS = (
    ("a missing uplink is not refused", 3, 'if ! ip link show "${iface}" 1>/dev/null 2>&1; then', "if false; then"),
    ("the default route is not refused", 3, "'{ for (n = 1; n < NF; n++) if ($n == \"dev\" && $(n + 1) == want) found = 1 } END { exit !found }'", "'END { exit 1 }'"),
    ("an IPv4 address is not refused", 3, 'if [ -n "${addrs}" ]; then', "if false; then"),
    ("the check is never called", 4, 'check_uplink "$bridge" "$iface" || exit 1', "true"),
    ("any default route refuses", 3, '$(n + 1) == want', '1'),
)


def part_init_mutants(parts, tmp):
    for name, idx, old, new in INIT_MUTANTS:
        p = list(parts)
        if p[idx].count(old) != 1:
            fail("8: init mutant %r no longer applies: %r is not in the rendered script exactly once" % (name, old[:50]))
            mutants.append((name, False))
            continue
        p[idx] = p[idx].replace(old, new)
        bad = check_init_cases(p, tmp, "m%d" % len(mutants))
        mutants.append(("init: " + name, bool(bad)))


# ---------------------------------------------------------------------------------------------------------------- 8. mutants
def part_mutants(tmp, rr):
    comp = open(os.path.join(UMBRELLA, "templates", "compositions.yaml")).read()
    ext_tpl = open(os.path.join(UMBRELLA, "templates", "_external.tpl")).read()
    ext_yaml = open(os.path.join(UMBRELLA, "templates", "external-networks.yaml")).read()
    # each refusal's condition off
    for rid, mut, words in REFUSALS:
        marker = "{{- /* refusal:%s */ -}}\n" % rid
        i = ext_tpl.find(marker)
        if ext_tpl.count(marker) != 1:
            fail("8: the refusal %s has no unique `refusal:%s` marker in _external.tpl" % (rid, rid))
            mutants.append(("refusal " + rid, False))
            continue
        j = ext_tpl.find("\n", i + len(marker))
        if not ext_tpl[i + len(marker):j].startswith("{{- if "):
            fail("8: the line after the refusal:%s marker is not an `if`" % rid)
            mutants.append(("refusal " + rid, False))
            continue
        w = stage(UMBRELLA, tmp, "mut-" + rid)
        open(os.path.join(w, "templates", "_external.tpl"), "w").write(ext_tpl[:i + len(marker)] + "{{- if false -}}" + ext_tpl[j:])
        rc, out, err = helm(w, case(mut))
        # killed when the violating configuration no longer fails (the case in part 4 would then report it)
        mutants.append(("refusal " + rid, rc == 0 or any(x not in err for x in words)))
    # the merge, and the CR fields
    def mut_tpl(name, f, old, new, vals, check):
        w = stage(UMBRELLA, tmp, "mut-" + name.replace(" ", "-"), edits=((f, old, new),))
        if w is None:
            fail("8: mutant %r no longer applies: %r is not in %s exactly once" % (name, old[:50], f))
            mutants.append((name, False))
            return
        mutants.append((name, bool(check(w, vals))))

    def map_broken(w, vals):
        r = root_of(tmp, "mr-" + str(len(mutants)), w)
        s = specs(r, vals)
        return "__error__" in s or conf(s["neutron"], "auto_bridge_add") != {"br-ex": "eth1"}

    def crs_broken(field):
        def f(w, vals):
            rc, out, err = helm(w, vals)
            if rc != 0:
                return True
            for d in docs_of(out):
                if d["kind"] == "NeutronNetwork" and d["metadata"]["name"] == "external-public":
                    return field not in d["spec"]["network"] or d["spec"]["network"][field] in (False, None)
                if d["kind"] == "NeutronSubnet" and d["metadata"]["name"] == "external-public":
                    return field not in d["spec"]["subnet"]
            return True
        return f

    uplink_vals = {"profile": "full", "external": {"uplinks": {"default": "eth1"}}}
    mut_tpl("the neutron merge is removed", "templates/compositions.yaml",
            '{{- with include "osh.externalNeutronValues" (list $) | fromYaml }}', "{{- with dict }}", uplink_vals, map_broken)
    vlan_vals = ext(uplinks={"default": "eth1"})
    def vlan_broken(w, vals):
        r = root_of(tmp, "mv-" + str(len(mutants)), w)
        s = specs(r, vals)
        return "__error__" in s or "type_drivers" not in (conf(s["neutron"], "plugins", "ml2_conf", "ml2") or {})
    mut_tpl("the vlan type driver is dropped", "templates/_external.tpl", '{{- $_ := set $ml2 "type_drivers" "flat,vxlan,vlan" -}}', "", vlan_vals, vlan_broken)
    def mtu_broken(w, vals):
        r = root_of(tmp, "mm-" + str(len(mutants)), w)
        s = specs(r, vals)
        return "__error__" in s or "physical_network_mtus" not in (conf(s["neutron"], "plugins", "ml2_conf", "ml2") or {})
    mut_tpl("the physnet MTU is dropped", "templates/_external.tpl", '{{- if gt (int $plan.mtu) 0 -}}{{- $_ := set $ml2 "physical_network_mtus" (printf "external:%d" (int $plan.mtu)) -}}{{- end -}}', "", ext(mtu=1400), mtu_broken)
    def host_broken(w, vals):
        r = root_of(tmp, "mh-" + str(len(mutants)), w)
        s = specs(r, vals)
        return "__error__" in s or "hosts" not in ((conf(s["neutron"], "overrides") or {}).get("neutron_ovs-agent") or {})
    mut_tpl("the byHost overrides are dropped", "templates/_external.tpl", '{{- if $hosts -}}{{- $_ := set $ov "hosts" $hosts -}}{{- end -}}', "",
            {"profile": "full", "external": {"uplinks": {"byHost": {"node-a": "eth3"}}}}, host_broken)
    cr_vals = copy.deepcopy(VALID)
    cr_vals["external"]["networks"] = [NET]
    mut_tpl("router:external is dropped", "templates/external-networks.yaml", '    "router:external": true\n', "", cr_vals, crs_broken("router:external"))
    mut_tpl("the provider type is dropped", "templates/external-networks.yaml", '    "provider:network_type": {{ $n.type }}\n', "", cr_vals, crs_broken("provider:network_type"))
    mut_tpl("the physnet is dropped", "templates/external-networks.yaml", '    "provider:physical_network": {{ $n.physnet | quote }}\n', "", cr_vals, crs_broken("provider:physical_network"))
    mut_tpl("the gateway is dropped", "templates/external-networks.yaml", "    gateway_ip: {{ $n.gateway }}\n", "", cr_vals, crs_broken("gateway_ip"))
    mut_tpl("the pools are dropped", "templates/external-networks.yaml", "    allocation_pools:\n", "    zz_pools:\n", cr_vals, crs_broken("allocation_pools"))
    vcr = ext(uplinks={"default": "eth1"})
    vcr["external"]["networks"] = [VLAN]
    def seg_broken(w, vals):
        rc, out, err = helm(w, vals)
        return rc != 0 or not any(d["kind"] == "NeutronNetwork" and "provider:segmentation_id" in d["spec"]["network"] for d in docs_of(out))
    mut_tpl("the vlan segment is dropped", "templates/external-networks.yaml", '{{- if $n.segmentationId }}\n    "provider:segmentation_id": {{ $n.segmentationId }}\n{{- end }}\n', "", vcr, seg_broken)
    # the deferral and the old-CRD refusal, each broken in a copy and run through part 6
    for name, edit in (
            ("deferral is a refusal again", ("{{- if $absent }}{{- $deferred = true }}{{- end }}",
                                              "{{- if $absent }}{{- fail \"absent\" }}{{- end }}")),
            ("absent CRDs are ignored (no deferral, no pending)", ("{{- if $absent }}{{- $deferred = true }}{{- end }}", "")),
            ("the pending reason is dropped", ('  reason: "waiting for neutron-kog\'s CRDs"\n', "")),
            ("the old-CRD refusal is removed", ("{{- if $missing }}", "{{- if false }}")),
            ("an entry that is gone is never let go", ('{{- $go := not (hasKey $wanted $o.metadata.name) }}', "{{- $go := false }}")),
            ("an entry that is gone is written for ever", ('"helm.sh/resource-policy" "" $o.metadata) "delete" }}{{- $go = false }}', '"helm.sh/resource-policy" "" $o.metadata) "delete" }}')),
            ("a CR in deletion is written again", ("{{- if $o.metadata.deletionTimestamp }}{{- $go = false }}{{- end }}", "")),
            ("the configurations go with the last entry", ("{{- $left = true }}", "")),
            ("somebody else's CR is taken", ('{{- if eq (dig "labels" "app.kubernetes.io/part-of" "" $o.metadata) "openstack-external-networks" }}', "{{- if true }}")),
            ("networks are let go without credentials", ("{{- if and $usable $live }}", "{{- if $live }}")),
            ("a let-go CR stays orphaned", ("    krateo.io/deletion-policy: delete\n", "    krateo.io/deletion-policy: orphan\n")),
            ("a let-go CR is still kept", ("    helm.sh/resource-policy: delete\n", "    helm.sh/resource-policy: keep\n")),
            ("a subnet of another network stays", ("{{- if and $was (ne $was $id) -}}", "{{- if false -}}")),
            ("a subnet of another network is not let go", ("{{- $replace = append $replace $n.crName -}}", ""))):
        before, live_before = len(fails), counts.get("live", 0)
        part_cluster(tmp, edit, "mut-" + str(len(mutants)))
        killed = len(fails) > before
        del fails[before:]
        counts["live"] = live_before   # a mutant run is not a live case: mutants are counted on their own
        mutants.append(("cluster: " + name, killed))
    for name, i in (("the network's", 0), ("the subnet's", 1)):
        for what, line in (("keep", "    helm.sh/resource-policy: keep\n"), ("orphan", "    krateo.io/deletion-policy: orphan\n")):
            parts = ext_yaml.split(line)
            if len(parts) != 3:
                fail("8: `%s` is not in external-networks.yaml exactly twice" % line.strip())
                mutants.append(("cluster: %s %s is dropped" % (name, what), False))
                continue
            body = parts[0] + ("" if i == 0 else line) + parts[1] + ("" if i == 1 else line) + parts[2]
            before, live_before = len(fails), counts.get("live", 0)
            part_cluster(tmp, (ext_yaml, body), "mut-" + str(len(mutants)))
            mutants.append(("cluster: %s %s is dropped" % (name, what), len(fails) > before))
            del fails[before:]
            counts["live"] = live_before
    # the init guard's own call, in the chart: the loop must still call check_uplink
    chart_edit = ("templates/bin/_neutron-openvswitch-agent-init.sh.tpl", '    check_uplink "$bridge" "$iface" || exit 1\n', "")
    wn = stage(NEUTRON, tmp, "mut-neutron-nocall", toolkit=True, edits=(chart_edit,))
    if wn is None:
        fail("8: the chart mutant that removes the call to check_uplink no longer applies")
        mutants.append(("chart: the call to check_uplink is removed", False))
    else:
        d = render_neutron(wn, {}, "no-call")
        sc = ""
        for x in d or []:
            if x.get("kind") in ("ConfigMap", "Secret") and text_of(x, INIT):
                sc = text_of(x, INIT)
        parts = init_parts(sc)
        mutants.append(("chart: the call to check_uplink is removed", bool(parts and check_init_cases(parts, tmp, "nocall"))))


# ---------------------------------------------------------------------------------------------------------------- main
def main():
    tmp = tempfile.mkdtemp()
    try:
        part_off(tmp)
        rr = root_of(tmp, "root", UMBRELLA)
        cases = part_mapping(rr)
        w = part_chart(cases, tmp)
        real = stage(UMBRELLA, tmp, "umbrella")
        part_refusals(real)
        part_crs(real)
        part_cluster(tmp)
        res = part_init(w, cases.get("all") or {}, tmp)
        if res:
            part_init_mutants(res[1], tmp)
        part_mutants(tmp, rr)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for name, killed in mutants:
        if not killed:
            fail("8: mutant SURVIVED: %s" % name)
    count("mutants", len(mutants))
    needed = ("off-render", "off-spec", "on-spec", "map", "ds", "labels", "refusal", "schema", "cr", "live", "init", "mutants")
    empty = [k for k in needed if not counts.get(k)]
    if not fails and counts.get("live") != LIVE_CASES:
        fail("6: %s live cases were counted, the gate declares %d (LIVE_CASES): a case was dropped, or a mutant run was counted"
             % (counts.get("live"), LIVE_CASES))
    if fails:
        print("FAILED: %d problem(s)" % len(fails))
        for f in fails:
            print("  - " + f)
        return 1
    if empty:
        print("FAILED MEASUREMENT: nothing was checked for %s" % empty)
        return 2
    print("OK: external networking; checked %s; %d/%d mutants killed" % (
        ", ".join("%s %d" % (k, v) for k, v in sorted(counts.items())), sum(1 for _, k in mutants if k), len(mutants)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
