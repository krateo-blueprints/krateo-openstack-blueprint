#!/usr/bin/env python3
"""Every switch of a chart does what it says: the form offers only switches there are, TLS reaches the database URL, and the API
server of each chart runs with threads and keeps its statistics to itself.

    hack/validate-chart-switches.py [repo-root] [--self-test]

For every component chart:

  1. each `manifests.*` in values.schema.json is in values.yaml, and a template reads each one in values.yaml. Otherwise the form
     offers a switch that does nothing. A switch the schema only accepts as `false` is a removed one, kept for older orders.
  2. each uWSGI section (`conf.<name>_uwsgi.uwsgi`) keeps `stats` on 127.0.0.1, and has `threads` above 1. uWSGI's statistics
     name every request with its address, to whoever asks. And with one thread, one slow request stops the API.
  3. with `tls.oslo_db: true` and its issuer, every MariaDB URL in the rendered Secrets and ExternalSecrets carries `ssl_ca`.
     Upstream mounts the certificate and, in several charts, leaves the URL alone: the connection is then not encrypted, and
     nothing says so. A chart may refuse the switch instead. Each chart is rendered twice: alone, and as the umbrella delivers it
     (hack/umbrella_spec.py), because the URL with a generated password is written by another template.

  4. with `manifests.network_policy: true` the chart renders, with a NetworkPolicy in it. Where it renders a Service, every
     such policy has an ingress rule: one without lets nothing in.

  5. a switch whose program is not in the chart's default image (hack/oslo-config-dir-programs.yaml, not_in_image) is refused
     while the image is that default, and renders with another image. The listed image is the chart's default: a new
     image is a new measurement.

--self-test breaks a copy of one chart for each rule and expects the fault to be found.

Fails when PyYAML or helm is missing, when a chart does not render, and when a rule found nothing to check.
"""
import base64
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gate_values  # noqa: E402
import umbrella_spec  # noqa: E402

# Not component charts: the umbrella renders no pod, and the other one is not OpenStack-Helm's.
OTHER = {"openstack", "openstack-monitoring"}
# A URL of an ExternalSecret has the password as an action, {{ .pw_x | urlquery }}, with spaces in it.
URL = re.compile(r"mysql\+pymysql://(?:\{\{[^{}]*\}\}|[^\s\"'<>])+")
ISSUER = {"host_fqdn_override": {"default": {"tls": {"issuerRef": {"name": "gate-issuer", "kind": "ClusterIssuer"}}}}}


def merged(base, extra):
    out = dict(base or {})
    for k, v in (extra or {}).items():
        out[k] = merged(out.get(k), v) if isinstance(v, dict) and isinstance(out.get(k), (dict, type(None))) else v
    return out


def templates_text(chart):
    out = []
    for d, _, files in os.walk(os.path.join(chart, "templates")):
        out += [open(os.path.join(d, f)).read() for f in files]
    return "\n".join(out)


def switches(chart):
    """(number of switches, faults) of rule 1."""
    values = (yaml.safe_load(open(os.path.join(chart, "values.yaml"))) or {}).get("manifests") or {}
    schema = json.load(open(os.path.join(chart, "values.schema.json")))
    offered = (((schema.get("properties") or {}).get("manifests") or {}).get("properties")) or {}
    text = templates_text(chart)
    bad = ["values.schema.json offers manifests.%s, which values.yaml does not have" % k for k, v in sorted(offered.items())
           if k not in values and not (v.get("enum") == [False] or v.get("const") is False)]
    bad += ["no template reads manifests.%s" % k for k in sorted(values) if not re.search(r"\b%s\b" % re.escape(k), text)]
    return len(values), bad


def uwsgi(chart):
    """(number of uWSGI sections, faults) of rule 2."""
    conf = (yaml.safe_load(open(os.path.join(chart, "values.yaml"))) or {}).get("conf") or {}
    n, bad = 0, []
    for name, section in sorted(conf.items()):
        u = section.get("uwsgi") if name.endswith("_uwsgi") and isinstance(section, dict) else None
        if not isinstance(u, dict):
            continue
        n += 1
        if not str(u.get("stats") or "127.0.0.1:").startswith("127.0.0.1:"):
            bad.append("conf.%s.uwsgi.stats is %s, not on 127.0.0.1" % (name, u["stats"]))
        if not str(u.get("threads") or "").isdigit() or int(u["threads"]) < 2:
            bad.append("conf.%s.uwsgi.threads is %s: one slow request stops the API" % (name, u.get("threads")))
    return n, bad


def render(chart, values):
    with tempfile.TemporaryDirectory() as tmp:
        w = os.path.join(tmp, "c")
        shutil.copytree(chart, w)
        cy = os.path.join(w, "Chart.yaml")
        body = open(cy).read()
        open(cy, "w").write(body.replace("CHART_VERSION", "0.0.0-gate"))
        if "helm-toolkit" in body:
            shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(w, "charts", "helm-toolkit"), dirs_exist_ok=True)
        vf = os.path.join(tmp, "v.yaml")
        open(vf, "w").write(yaml.safe_dump(values or {}))
        r = subprocess.run(["helm", "template", "gate-tls", w, "--namespace", "openstack", "-f", vf], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None, r.stderr.strip()


def urls(rendered):
    """{object: [URLs]} of every Secret and ExternalSecret."""
    out = {}
    for d in yaml.safe_load_all(rendered):
        if not isinstance(d, dict) or d.get("kind") not in ("Secret", "ExternalSecret"):
            continue
        text = [yaml.safe_dump(d, width=100000)]
        text += [base64.b64decode(v).decode("utf-8", "replace") for v in (d.get("data") or {}).values()] if d["kind"] == "Secret" else []
        text += [str(v) for v in (((d.get("spec") or {}).get("target") or {}).get("template") or {}).get("data", {}).values()]
        found = sorted({u for t in text for u in URL.findall(t)})
        if found:
            out["%s/%s" % (d["kind"], d["metadata"]["name"])] = found
    return out


def tls(name, chart, spec):
    """(number of URLs, faults, refused) of rule 3."""
    values = yaml.safe_load(open(os.path.join(chart, "values.yaml"))) or {}
    if "oslo_db" not in (values.get("tls") or {}):
        return 0, [], False
    dbs = [k for k in values.get("endpoints") or {} if k.startswith("oslo_db")]
    on = {"tls": {"oslo_db": True}, "endpoints": {k: ISSUER for k in dbs}}
    n, bad = 0, []
    for mode, base in (("alone", {}), ("as the umbrella delivers it", spec)):
        base = merged(base, gate_values.values_for(name, ROOT))
        out, err = render(chart, merged(base, on))
        if out is None:
            if "tls.oslo_db" in err and render(chart, base)[0] is not None:
                return 0, [], True
            bad.append("%s: does not render with tls.oslo_db: %s" % (mode, err[:300]))
            continue
        for obj, found in urls(out).items():
            n += len(found)
            # Never the URL itself: it holds a password.
            bad += ["%s: %s holds %d database URL(s) without ssl_ca" % (mode, obj, k) for k in [sum("ssl_ca=" not in u for u in found)] if k]
    return n, bad, False


def netpol(name, chart, spec):
    """(1 if the chart has the switch, faults) of rule 4."""
    values = yaml.safe_load(open(os.path.join(chart, "values.yaml"))) or {}
    if "network_policy" not in (values.get("manifests") or {}):
        return 0, []
    base = merged(spec, gate_values.values_for(name, ROOT))
    out, err = render(chart, merged(base, {"manifests": {"network_policy": True}}))
    if out is None:
        return 1, ["does not render with manifests.network_policy: %s" % err[:300]]
    docs = [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]
    policies = [d for d in docs if d.get("kind") == "NetworkPolicy"]
    if not policies:
        return 1, ["manifests.network_policy renders no NetworkPolicy"]
    if not any(d.get("kind") == "Service" for d in docs):
        return 1, []
    return 1, ["NetworkPolicy %s has no ingress rule, so nothing reaches the pods it selects" % d["metadata"]["name"]
               for d in policies if not (d.get("spec") or {}).get("ingress")]


def absent_programs():
    with open(os.path.join(ROOT, "hack", "oslo-config-dir-programs.yaml")) as f:
        return (yaml.safe_load(f) or {}).get("not_in_image") or []


def not_in_image(entry, chart, spec):
    """Faults of rule 5 for one entry of not_in_image."""
    values = yaml.safe_load(open(os.path.join(chart, "values.yaml"))) or {}
    switch, key = entry["switch"], entry["image_key"]
    default = ((values.get("images") or {}).get("tags") or {}).get(key)
    if default != entry["image"]:
        return ["images.tags.%s is %s, but not_in_image was measured in %s: look for %s in the new image" % (
            key, default, entry["image"], entry["name"])]
    if (values.get("manifests") or {}).get(switch) is not False:
        return ["manifests.%s is not off by default" % switch]
    base = merged(spec, gate_values.values_for(entry["chart"], ROOT))
    on = merged(base, {"manifests": {switch: True}})
    bad = []
    out, err = render(chart, on)
    if out is not None:
        bad.append("manifests.%s renders with the default image, which does not contain %s" % (switch, entry["name"]))
    elif "manifests.%s cannot be switched on" % switch not in err:
        bad.append("manifests.%s does not render, but not with its refusal: %s" % (switch, err[:300]))
    own = gate_values.own_image(entry)
    out, err = render(chart, merged(on, {"images": {"tags": {key: own}}}))
    if out is None or own not in out:
        bad.append("manifests.%s does not render its workload with an image of one's own: %s" % (switch, err[:300]))
    return bad


def self_test_absent(specs):
    """Breaks a copy of the chart of the first not_in_image entry, twice."""
    entries = absent_programs()
    if not entries:
        return ["self-test: not_in_image has no entry"]
    entry, fails = entries[0], []
    name = entry["chart"]
    for what, rel, old, new in (
            ("a switch nobody refuses", "templates/validate.yaml", '"switch" "%s"' % entry["switch"], '"switch" "gate_not_there"'),
            ("an image that was not measured", "values.yaml", "%s: %s" % (entry["image_key"], entry["image"]),
             "%s: %s-other" % (entry["image_key"], entry["image"]))):
        with tempfile.TemporaryDirectory() as tmp:
            c = os.path.join(tmp, "chart")
            shutil.copytree(os.path.join(ROOT, "blueprints", name, "chart"), c)
            if not_in_image(entry, c, specs.get(name) or {}):
                fails.append("self-test: %s: %s as it is has a fault already" % (what, name))
                continue
            p = os.path.join(c, rel)
            text = open(p).read()
            if old not in text:
                fails.append("self-test: %s: nothing to break in %s" % (what, rel))
                continue
            open(p, "w").write(text.replace(old, new))
            if not not_in_image(entry, c, specs.get(name) or {}):
                fails.append("self-test: %s was not found" % what)
    return fails


def self_test(specs):
    """Breaks a copy of glance, one place per rule."""
    fails = []
    src = os.path.join(ROOT, "blueprints", "glance", "chart")
    plants = [
        ("a switch the values do not have", "values.schema.json", '"manifests": {\n      "type": "object",', None, lambda c: switches(c)[1]),
        ("a switch no template reads", "values.yaml", "\nmanifests:\n", "\nmanifests:\n  gate_nobody_reads: false\n", lambda c: switches(c)[1]),
        ("statistics for everybody", "values.yaml", "stats: 127.0.0.1:1717", "stats: 0.0.0.0:1717", lambda c: uwsgi(c)[1]),
        ("one thread", "values.yaml", "      threads: 16\n", "      threads: 1\n", lambda c: uwsgi(c)[1]),
        ("a network policy from a helper that does not exist", "templates/network_policy.yaml",
         "manifests.kubernetes_network_policy", "manifests.network_policy_list", lambda c: netpol("glance", c, specs["glance"])[1]),
        ("a network policy that lets nothing in", "values.yaml", "network_policy:\n  glance:\n", "network_policy:\n  gate:\n",
         lambda c: netpol("glance", c, specs["glance"])[1]),
        ("a URL without TLS", "templates/secret-etc.yaml", "&ssl_ca=", "&gate=", lambda c: tls("glance", c, specs["glance"])[1]),
    ]
    for what, rel, old, new, check in plants:
        with tempfile.TemporaryDirectory() as tmp:
            c = os.path.join(tmp, "chart")
            shutil.copytree(src, c)
            if check(c):
                fails.append("self-test: %s: glance as it is has a fault already" % what)
                continue
            p = os.path.join(c, rel)
            if new is None:
                s = json.load(open(p))
                s["properties"]["manifests"]["properties"]["gate_not_there"] = {"type": "boolean"}
                json.dump(s, open(p, "w"))
            else:
                text = open(p).read()
                if old not in text:
                    fails.append("self-test: %s: nothing to break in %s" % (what, rel))
                    continue
                open(p, "w").write(text.replace(old, new))
            if not check(c):
                fails.append("self-test: %s was not found" % what)
    return fails


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    try:
        specs = umbrella_spec.specs(ROOT, {"profile": "full", "storage": umbrella_spec.ceph_external_values()})
    except umbrella_spec.SpecError as e:
        print("FAILED MEASUREMENT: %s" % e)
        return 2
    if "--self-test" in sys.argv:
        fails = self_test(specs) + self_test_absent(specs)
        for f in fails:
            print("FAIL: " + f)
        print("OK: every planted fault was found" if not fails else "%d fault(s) not found" % len(fails))
        return 1 if fails else 0
    fails, n1, n2, n3, n4, refused = [], 0, 0, 0, 0, []
    bp = os.path.join(ROOT, "blueprints")
    names = sorted(d for d in os.listdir(bp) if os.path.isfile(os.path.join(bp, d, "chart", "values.yaml")) and d not in OTHER)
    for name in names:
        chart = os.path.join(bp, name, "chart")
        n, bad = switches(chart)
        n1 += n
        m, more = uwsgi(chart)
        n2 += m
        k, last, no = tls(name, chart, specs.get(name) or {})
        n3 += k
        refused += [name] if no else []
        p, policy = netpol(name, chart, specs.get(name) or {})
        n4 += p
        fails += ["%s: %s" % (name, b) for b in bad + more + last + policy]
    absent = absent_programs()
    for e in absent:
        chart = os.path.join(bp, e["chart"], "chart")
        fails += ["%s: %s" % (e["chart"], b) for b in not_in_image(e, chart, specs.get(e["chart"]) or {})]
    for n, what in ((n1, "switches"), (n2, "uWSGI sections"), (n3, "database URLs"), (n4, "network policy switches"),
                    (len(absent), "programs absent from their image")):
        if not n:
            fails.append("no %s found: nothing was checked" % what)
    for f in fails:
        print("FAIL: " + f)
    if fails:
        return 1
    print("OK: %d charts: %d switches, %d uWSGI sections, %d database URLs with TLS, %d network policies, %d switches refused "
          "with the default image; tls.oslo_db refused by: %s"
          % (len(names), n1, n2, n3, n4, len(absent), ", ".join(refused) or "none"))
    return 0


ROOT = os.path.abspath(next((a for a in sys.argv[1:] if not a.startswith("-")), os.path.dirname(HERE)))
if __name__ == "__main__":
    sys.exit(main())
