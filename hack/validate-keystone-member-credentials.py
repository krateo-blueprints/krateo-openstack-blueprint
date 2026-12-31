#!/usr/bin/env python3
"""keystone's oidc.memberLastingCredentials decides four rules of policy.yaml, and nothing else.

    hack/validate-keystone-member-credentials.py [repo-root]

The keystone chart is rendered and the policy.yaml in Secret keystone-etc is read:
  * default, and true: exactly conf.policy (empty by default), so an install that does not set the value is unchanged;
  * false: exactly the four rules of RULES, with and without OIDC configured;
  * false with rules in conf.policy: a rule of the same name wins, any other is kept beside the four;
    conf.policy that refuses all of them to everybody ("!") stays as it is, with true and with false;
  * identity:create_trust is never written by the chart: Heat makes a trust in the person's name for a stack;
  * a value that is not a boolean is refused by the schema;
  * keystone-api's pod template changes with the value, so the running pods take the rules;
  * the umbrella hands componentValues.keystone.oidc.memberLastingCredentials to the keystone component as it is, and
    the chart rendered with exactly what the umbrella hands over gives the same rules.

PLANTED cases: the same checks run on copies of the chart with one fault each (PLANTS). Each must be noticed: a check
that passes a broken chart has measured nothing. Fails when helm or PyYAML is missing.
"""
import base64
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import umbrella_spec  # noqa: E402

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
ADMIN = "rule:admin_required"
RULES = {
    "identity:create_application_credential": ADMIN + " and user_id:%(user_id)s",
    "identity:ec2_create_credential": ADMIN,
    "identity:create_credential": ADMIN,
    "identity:update_credential": ADMIN,
}
OWN = {"identity:create_credential": "!", "identity:list_projects": ADMIN}
REFUSED = dict({r: "!" for r in RULES}, **{"identity:create_trust": "!"})
OIDC_VALUES = os.path.join(ROOT, "hack", "tests", "keystone_oidc", "enabled-values.yaml")
POLICY_TPL = os.path.join("templates", "_policy.tpl")
ETC = os.path.join("templates", "configmap-etc.yaml")
# name: (file, text in it, what replaces it)
PLANTS = {
    "the rules are rendered by default": (POLICY_TPL, '"false" -}}', '"true" -}}'),
    "a rule is missing": (POLICY_TPL, '      "identity:update_credential" "rule:admin_required" -}}', "  -}}"),
    "a rule is open to everybody": (POLICY_TPL, '"identity:ec2_create_credential" "rule:admin_required"',
                                    '"identity:ec2_create_credential" ""'),
    "the chart's rule wins over conf.policy": (POLICY_TPL, "merge $policy $rules", "merge $rules $policy"),
    "create_trust is written too": (POLICY_TPL, "{{- $rules := dict", '{{- $rules := dict "identity:create_trust" "!"'),
    "policy.yaml does not use the rules": (ETC, 'include "keystone.policy" $envAll', "toYaml .Values.conf.policy"),
}


class Broken(Exception):
    pass


def helm(chart, values):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
        yaml.safe_dump(values, f)
        f.flush()
        return subprocess.run(["helm", "template", "keystone", chart, "--namespace", "openstack", "-f", f.name],
                              capture_output=True, text=True)


def render(chart, values):
    """(policy.yaml as a dict, keystone-api's pod template annotations)"""
    r = helm(chart, values)
    if r.returncode != 0:
        raise Broken("keystone does not render: " + r.stderr.strip()[-300:])
    policy = notes = None
    for d in yaml.safe_load_all(r.stdout):
        if not d:
            continue
        if d.get("kind") == "Secret" and d["metadata"]["name"] == "keystone-etc":
            policy = yaml.safe_load(base64.b64decode(d["data"]["policy.yaml"]).decode())
        if d.get("kind") == "Deployment" and d["metadata"]["name"] == "keystone-api":
            notes = d["spec"]["template"]["metadata"].get("annotations") or {}
    if policy is None or notes is None:
        raise Broken("no policy.yaml in Secret keystone-etc, or no Deployment keystone-api: nothing was measured")
    return policy, notes


def order(value):
    return {"oidc": {"memberLastingCredentials": value}}


def check(chart, umbrella):
    """The faults of one chart directory, as a list of texts; `umbrella` is what the umbrella hands to keystone."""
    fails = []

    def want(name, values, expected):
        got = render(chart, values)[0]
        if got != expected:
            fails.append("%s: policy.yaml is %s, want %s" % (name, got, expected))

    want("default", {}, {})
    want("true", order(True), {})
    want("default with conf.policy", {"conf": {"policy": OWN}}, OWN)
    want("false", order(False), RULES)
    want("false with conf.policy", dict(order(False), conf={"policy": OWN}), dict(RULES, **OWN))
    want("true with all of them refused in conf.policy", dict(order(True), conf={"policy": REFUSED}), REFUSED)
    want("false with all of them refused in conf.policy", dict(order(False), conf={"policy": REFUSED}), REFUSED)
    with open(OIDC_VALUES) as f:
        oidc = yaml.safe_load(f)
    oidc["oidc"]["memberLastingCredentials"] = False
    want("false with OIDC configured", oidc, RULES)
    want("false, as the umbrella hands it over", umbrella, RULES)
    if render(chart, {})[1] == render(chart, order(False))[1]:
        fails.append("keystone-api's pod template is the same with false: the running pods would keep the old rules")
    r = helm(chart, order("no"))
    if r.returncode == 0 or "memberLastingCredentials" not in r.stderr:
        fails.append("the text \"no\" is not refused by the schema: %s" % (r.stderr.strip()[-200:] or "it renders"))
    return fails


def prepare(tmp, name):
    w = os.path.join(tmp, name)
    shutil.copytree(os.path.join(ROOT, "blueprints", "keystone", "chart"), w)
    cy = os.path.join(w, "Chart.yaml")
    with open(cy) as f:
        text = f.read()
    with open(cy, "w") as f:
        f.write(text.replace("CHART_VERSION", "0.0.0-gate"))
    os.makedirs(os.path.join(w, "charts"), exist_ok=True)
    shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(w, "charts", "helm-toolkit"))
    return w


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    fails = []
    try:
        handed = umbrella_spec.specs(ROOT, {"componentValues": {"keystone": order(False)}}).get("keystone") or {}
    except umbrella_spec.SpecError as e:
        print("FAIL: %s" % e)
        return 1
    if (handed.get("oidc") or {}).get("memberLastingCredentials") is not False:
        fails.append("the umbrella does not hand the value over: oidc is %r" % handed.get("oidc"))
    with tempfile.TemporaryDirectory() as tmp:
        try:
            fails += check(prepare(tmp, "chart"), handed)
        except Broken as e:
            fails.append(str(e))
        noticed = 0
        for i, (name, (path, old, new)) in enumerate(PLANTS.items()):
            w = prepare(tmp, "plant-%d" % i)
            with open(os.path.join(w, path)) as f:
                text = f.read()
            if text.count(old) != 1:
                fails.append("planted case %r: its text is in %s %d times, want once" % (name, path, text.count(old)))
                continue
            with open(os.path.join(w, path), "w") as f:
                f.write(text.replace(old, new))
            try:
                found = check(w, handed)
            except Broken as e:  # a plant must be noticed by a check, not by a chart that no longer renders
                fails.append("planted case %r: %s" % (name, e))
                continue
            if found:
                noticed += 1
                print("planted, noticed: %s (%s)" % (name, found[0][:110]))
            else:
                fails.append("planted case not noticed: %s" % name)
    for f in fails:
        print("FAIL: " + f)
    print("keystone's oidc.memberLastingCredentials: %d planted case(s) noticed of %d; %d failure(s)"
          % (noticed, len(PLANTS), len(fails)))
    return 1 if fails else 0


sys.exit(main())
