#!/usr/bin/env python3
"""accessEndLimitSeconds: how long access can last after a sign-in is ended, held to a stated limit. And, with or without a
limit, heat refused where Keystone's settings leave it unable to work: both read the same settings.

    hack/validate-access-end-limit.py [repo-root]

  1. blueprints/openstack/chart/files/access-end.json is what hack/gen-access-end.py makes of the charts. Planted: a
     changed default of the keystone chart turns --check red, and once generated again the umbrella calculates with it;
     a component the generator does not know fails it.
  2. Unset, the render and every component's spec hold nothing of it. Set far above, the render differs from the unset
     one by the ConfigMap alone.
  3. The sum. An order with OIDC (a must-pass order of hack/fixtures/privileged-fields) renders at exactly the sum and is
     refused one second below it, naming the sum, the limit and the values to lower; the same with nova; numbers as
     integers (--set, as an order's), as floats (-f) and as strings; a time the order leaves out is the chart's default.
     Server consoles close by default: an order that sets nothing renders enforce_session_timeout true and no token_ttl
     (Nova's 600) into nova.conf, false is rendered when set, and a nova chart without the default is reported (planted).
  4. What cannot be held to a limit is refused: the console limit off or not a truth value; a time that is no whole
     number, or null; OIDCSessionMaxDuration 0, in a condition or in one of two virtual hosts only; another AuthType, an
     included file, a template expression; trusts not refused by "!", also with keystone's
     oidc.memberLastingCredentials false; heat selected; another credential rule neither "!" nor covered by that setting,
     or set in conf.policy, which wins over it; oauth1; another policy file; extra configuration files;
     a console time in another place of nova's values.
  5. What the limit was checked with is what runs: the umbrella's spec for keystone and nova, rendered by their charts,
     has these numbers in keystone.conf and nova.conf; with oidc.memberLastingCredentials false, keystone's policy.yaml has
     that setting's rules and "!" for trusts, also from a chart without the setting, and the ConfigMap names
     administrators' own credentials as not counted.
  6. Wrong versions of the template must each fail a case of 3 or 4.
  7. Heat. Refused when it is selected and trusts are refused by "!", or the sign-in methods are set without ec2credential:
     listed in `enabled`, brought in by a profile, or a dependency of a listed component. Accepted with Keystone's default
     methods, with ec2credential in a text or a list, and every order without heat, whatever these two settings are. With
     both faults, or with a limit as well, one message. Wrong versions of the check must each fail a case. Magnum is the one
     component that brings heat, and no order may list it, so this part runs on a copy without `withheld`.

Requires: pyyaml, helm.
"""
import base64
import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import umbrella_spec  # noqa: E402

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
UMBRELLA = ROOT / "blueprints/openstack/chart"
GEN = ROOT / "hack/gen-access-end.py"
FIXTURE = ROOT / "hack/fixtures/privileged-fields/0.5.5-openstack-cr-external.yaml"
KEY = "accessEndLimitSeconds"
NAME = "openstack-access-end"
RULES = ["identity:create_application_credential", "identity:create_trust", "identity:ec2_create_credential",
         "identity:create_credential"]
bad = []


def check(label, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok or not detail else f": {str(detail)[-700:]}"))
    if not ok:
        bad.append(label)


def stage(src, dst):
    shutil.copytree(src, dst)
    p = dst / "Chart.yaml"
    text = p.read_text()
    p.write_text(text.replace("CHART_VERSION", "0.0.0-gate"))
    if "helm-toolkit" in text:
        (dst / "charts").mkdir(exist_ok=True)
        shutil.copytree(ROOT / "charts/helm-toolkit", dst / "charts/helm-toolkit")
    return dst


def helm(chart, values, extra=()):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump(values, f)
    r = subprocess.run(["helm", "template", "openstack-gate", str(chart), "--namespace", "openstack", "-f", f.name, *extra],
                       capture_output=True, text=True)
    Path(f.name).unlink()
    return r.returncode, r.stdout, r.stderr


def configmap(out):
    for d in yaml.safe_load_all(out):
        if isinstance(d, dict) and d.get("kind") == "ConfigMap" and d["metadata"]["name"] == NAME:
            return d["data"]
    return None


def put(tree, path, value):
    """Set the value at a list of keys."""
    for part in path[:-1]:
        tree = tree.setdefault(part, {})
    tree[path[-1]] = value


KS = ["componentValues", "keystone", "conf", "keystone"]
WSGI = ["componentValues", "keystone", "conf", "wsgi_keystone"]
POLICY = ["componentValues", "keystone", "conf", "policy"]
SETTING = ["componentValues", "keystone", "oidc", "memberLastingCredentials"]
TRUST = {"identity:create_trust": "!"}
CONSOLE = ["componentValues", "nova", "conf", "nova", "consoleauth"]

oidc = yaml.safe_load(FIXTURE.read_text())
# The fixture is a published order, kept as it was. Keystone's chart now wants the module's variable here, not a header's name.
oidc["componentValues"]["keystone"]["conf"]["keystone"]["openid"]["remote_id_attribute"] = "OIDC-iss"
chart_values = {n: yaml.safe_load((ROOT / f"blueprints/{n}/chart/values.yaml").read_text()) for n in ("keystone", "nova")}
TOKEN_DEFAULT = chart_values["keystone"]["conf"]["keystone"]["token"]["expiration"]
SESSION = int(re.search(r"^\s*OIDCSessionMaxDuration (\d+)$", oidc["componentValues"]["keystone"]["conf"]["wsgi_keystone"],
                        re.M).group(1))
TOKEN = int(oidc["componentValues"]["keystone"]["conf"]["keystone"]["token"]["expiration"])


def order(limit, *changes, base=oidc):
    """A copy of `base` with a limit and (path, value) changes; a callable value gets the text there."""
    v = copy.deepcopy(base)
    if limit is not None:
        v[KEY] = limit
    for path, value in changes:
        if callable(value):
            node = v
            for part in path:
                node = node[part]
            changed = value(node)
            if changed == node:
                sys.exit(f"a planted case changes nothing at {'.'.join(path)}: the fixture moved")
            value = changed
        put(v, path, copy.deepcopy(value))
    return v


NOVA = [(["enabled"], ["keystone", "horizon", "nova"]), (CONSOLE, {"enforce_session_timeout": True, "token_ttl": 300})]
MEMBERS_OFF = [(POLICY, TRUST), (SETTING, False)]
# No OIDC: password sign-ins only.
PLAIN = {"profile": "identity", "componentValues": {"keystone": {"conf": {
    "keystone": {"auth": {"methods": "password,token"}, "token": {"expiration": 3600}},
    "policy": {r: "!" for r in RULES}}}}}
BIG = 9999999


def without_session(text):
    return re.sub(r"(?m)^\s*OIDCSessionMaxDuration .*\n", "", text)


def session(line):
    return lambda text: re.sub(r"(?m)^(\s*)OIDCSessionMaxDuration .*$", lambda m: m.group(1) + line, text)


def second_host(text):
    """The setting in the first of two virtual hosts only."""
    return without_session(text).replace("<VirtualHost *:", "<VirtualHost *:1>\nOIDCSessionMaxDuration 60\n</VirtualHost>\n"
                                         "<VirtualHost *:", 1)


def within_host(text):
    """The setting inside the only virtual host."""
    return re.sub(r"(<VirtualHost [^\n]*>\n)", r"\1OIDCSessionMaxDuration 60\n", without_session(text), count=1)


def sums():
    """[(label, order, longest seconds)]: renders at the sum, refused one second below it."""
    s = SESSION + TOKEN
    return [
        ("session and token", order(None), s),
        ("session, token and console", order(None, *NOVA), s + 300),
        ("console time as a string", order(None, *NOVA, (CONSOLE + ["token_ttl"], "300")), s + 300),
        ("console limit \"True\"", order(None, *NOVA, (CONSOLE + ["enforce_session_timeout"], "True")), s + 300),
        ("console time left out: nova's 600", order(None, NOVA[0], (CONSOLE, {"enforce_session_timeout": True})), s + 600),
        ("the console settings left out: the nova chart closes consoles", order(None, NOVA[0]), s + 600),
        ("the console time's former name", order(None, NOVA[0], (CONSOLE, {"enforce_session_timeout": True}),
                                                 (CONSOLE[:-1] + ["DEFAULT"], {"console_token_ttl": 120})), s + 120),
        ("token time as a string", order(None, (KS + ["token", "expiration"], "1800")), SESSION + 1800),
        ("token time left out: the chart's default", order(None, (KS + ["token"], {})), SESSION + TOKEN_DEFAULT),
        ("session time left out: mod_auth_openidc's 28800", order(None, (WSGI, without_session)), 28800 + TOKEN),
        ("session time in quotes, lower case", order(None, (WSGI, session('oidcsessionmaxduration "90"'))), 90 + TOKEN),
        ("session time in a comment only", order(None, (WSGI, session("# OIDCSessionMaxDuration 60"))), 28800 + TOKEN),
        ("session time under a condition only", order(None, (WSGI, session(
            "<IfDefine X>\nOIDCSessionMaxDuration 60\n</IfDefine>"))), 28800 + TOKEN),
        ("session time in one of two virtual hosts", order(None, (WSGI, second_host)), 28800 + TOKEN),
        ("session time in the only virtual host", order(None, (WSGI, within_host)), 60 + TOKEN),
        ("two session times: the longer", order(None, (WSGI, session(
            "OIDCSessionMaxDuration 60\nOIDCSessionMaxDuration 120"))), 120 + TOKEN),
        ("no OIDC: the token alone", order(None, base=PLAIN), 3600),
        ("members' credentials off by the setting", order(None, *MEMBERS_OFF), s),
        ("the setting, and one rule \"!\" as well", order(None, *MEMBERS_OFF, (POLICY + [RULES[0]], "!")), s),
        ("the setting true, and every rule \"!\"", order(None, (SETTING, True)), s),
    ]


def refusals():
    """[(label, order, text the message must hold)]: refused however high the limit is."""
    def nova(*c):
        return order(BIG, *NOVA, *c)

    off = "enforce_session_timeout must be true"
    out = [
        ("console limit off", nova((CONSOLE + ["enforce_session_timeout"], False)), off),
        ("console limit \"off\"", nova((CONSOLE + ["enforce_session_timeout"], "off")), off),
        ("console time null", nova((CONSOLE + ["token_ttl"], None)), None),
        ("console time 5m", nova((CONSOLE + ["token_ttl"], "5m")), "token_ttl"),
        ("console time octal", nova((CONSOLE + ["token_ttl"], "0300")), "token_ttl"),
        ("console time elsewhere in nova's values", nova((["componentValues", "nova", "conf", "overrides"], {
            "nova_compute": {"hosts": [{"name": "a", "conf": {"nova": {"consoleauth": {"token_ttl": 86400}}}}]}})),
         "outside conf.nova.consoleauth"),
        ("nova given files beside its configuration", nova((["componentValues", "nova", "pod", "etcSources"], {
            "nova_novncproxy": [{"secret": {"name": "x"}}]})), "componentValues.nova.pod.etcSources"),
        ("token time 1h", order(BIG, (KS + ["token", "expiration"], "1h")), "token.expiration"),
        ("token time 1.5", order(BIG, (KS + ["token", "expiration"], 1.5)), "token.expiration"),
        ("token time negative", order(BIG, (KS + ["token", "expiration"], -1)), "token.expiration"),
        ("token a list", order(BIG, (KS + ["token"], ["expiration"])), "token.expiration"),
        ("session time 0", order(BIG, (WSGI, session("OIDCSessionMaxDuration 0"))), "OIDCSessionMaxDuration 0"),
        ("session time a variable", order(BIG, (WSGI, session("OIDCSessionMaxDuration ${X}"))), "OIDCSessionMaxDuration ${X}"),
        ("session time a template expression", order(BIG, (WSGI, session("OIDCSessionMaxDuration {{ .Values.x }}"))),
         "template expression"),
        ("an access token as a sign-in", order(BIG, (WSGI, lambda t: t.replace("AuthType openid-connect",
                                                                               "AuthType auth-openidc", 1))), "auth-openidc"),
        ("a file included", order(BIG, (WSGI, session("OIDCSessionMaxDuration 60\nInclude /etc/x.conf"))), "includes another"),
        ("a file per provider", order(BIG, (WSGI, session("OIDCSessionMaxDuration 60\nOIDCMetadataDir /x"))),
         "OIDCMetadataDir"),
        *[(f"the federated method {m} without OIDC", order(BIG, (KS + ["auth", "methods"], f"password,token,{m}"), base=PLAIN),
           "federated sign-in") for m in ("openid", "mapped", "saml2", "x509")],
        ("oauth1 allowed", order(BIG, (KS + ["auth", "methods"], "password, oauth1,openid")), "oauth1"),
        ("the methods left out: Keystone's own allow oauth1", order(BIG, (KS + ["auth"], {})), "oauth1"),
        ("the methods' section null: Keystone's own allow oauth1", order(BIG, (KS + ["auth"], None)), "oauth1"),
        ("another policy file", order(BIG, (KS + ["oslo_policy"], {"policy_file": "/x"})), "policy files"),
        ("another policy directory", order(BIG, (KS + ["oslo_policy"], {"policy_dirs": "/x"})), "policy files"),
        ("keystone given files beside its configuration", order(BIG, (["componentValues", "keystone", "pod", "etcSources"], {
            "keystone_api": [{"secret": {"name": "x"}}]})), "componentValues.keystone.pod.etcSources"),
        ("no Keystone", {KEY: BIG, "enabled": ["memcached"]}, "no Keystone"),
        ("nothing set but the limit", {KEY: BIG, "profile": "identity"}, "identity:create_trust"),
    ]
    out += [
        ("the setting without \"!\" for trusts", order(BIG, (POLICY, {}), (SETTING, False)), "identity:create_trust to"),
        ("trusts left to administrators", order(BIG, *MEMBERS_OFF, (POLICY, {"identity:create_trust": "rule:admin_required"})),
         "this limit and Heat exclude each other"),
        ("the setting true", order(BIG, *MEMBERS_OFF, (SETTING, True)), "memberLastingCredentials must be false"),
        ("the setting left out", order(BIG, (POLICY, TRUST)), "memberLastingCredentials must be false"),
        ("heat selected", order(BIG, (["enabled"], ["keystone", "horizon", "heat"])), "the order selects heat"),
    ]
    for rule in RULES[:1] + RULES[2:] + ["identity:update_credential"]:
        out.append((f"the setting, but {rule} open in conf.policy", order(BIG, *MEMBERS_OFF, (POLICY + [rule], "role:member")),
                    f"conf.policy sets {rule}, which wins"))
    for rule in RULES:
        out.append((f"{rule} left out", order(BIG, (POLICY, lambda p, r=rule: {k: x for k, x in p.items() if k != r})), rule))
        out.append((f"{rule} open to a role", order(BIG, (POLICY + [rule], "role:member")), rule))
    return out


def run_cases(chart, quiet=False):
    """The labels of the cases of 3 and 4 that fail against `chart`; with quiet, no output and only the first one."""
    failed = []

    def one(label, ok, detail):
        if not ok:
            failed.append(label)
        if not quiet:
            check(label, ok, detail)

    for label, values, longest in sums():
        if quiet and failed:
            return failed
        rc, out, err = helm(chart, {**values, KEY: longest})
        cm = (configmap(out) or {}) if rc == 0 else {}
        one(f"3 {label}: renders at {longest}", rc == 0 and cm.get("longestSeconds") == str(longest)
            and cm.get("limitSeconds") == str(longest), err or cm)
        rc, out, err = helm(chart, {**values, KEY: longest - 1})
        named = [f"access can last {longest} seconds", f"{KEY} {longest - 1}", "Lower ", "conf.keystone.token.expiration"]
        if "nova" in (values.get("enabled") or []):
            named.append("Lower OIDCSessionMaxDuration in componentValues.keystone.conf.wsgi_keystone, "
                         "componentValues.keystone.conf.keystone.token.expiration, "
                         "componentValues.nova.conf.nova.consoleauth.token_ttl")
        one(f"3 {label}: refused at {longest - 1}", rc != 0 and all(n in err for n in named), err)
    for label, values, text in refusals():
        if quiet and failed:
            return failed
        rc, out, err = helm(chart, values)
        # A null in a values file is dropped by Helm where the chart has a default and kept where it has none; either
        # way it must not be read as a number: refused, or the program's own default.
        if text is None:
            cm = configmap(out) if rc == 0 else None
            one(f"4 {label}: refused, or read as nova's 600",
                (rc != 0 and "token_ttl" in err) or bool(cm) and cm["longestSeconds"] == str(SESSION + TOKEN + 600), err or cm)
        else:
            one(f"4 {label}: refused", rc != 0 and "cannot be held to it" in err and text in err, err)
    return failed


NO_TRUSTS = ('The order selects heat, but conf.policy of keystone sets identity:create_trust to "!". Heat makes a trust in the '
             "person's own name for every stack, so it cannot work here. Leave heat out.")
NO_EC2 = ("The order selects heat, but conf.keystone.auth.methods of keystone leaves out ec2credential. OpenStack 2026.2 then "
          "refuses the signed addresses that alarms and machines use to report to a stack. Add ec2credential, or leave heat out.")


def heat_cases():
    """[(label, order, the one message expected, or None when the order is accepted)]"""
    def ks(policy=None, **keystone):
        v = {}
        if policy is not None:
            v.setdefault("conf", {})["policy"] = {"identity:create_trust": policy}
        if "auth" in keystone:
            v.setdefault("conf", {})["keystone"] = {"auth": keystone["auth"]}
        if "member" in keystone:
            v["oidc"] = {"memberLastingCredentials": keystone["member"]}
        return {"componentValues": {"keystone": v}} if v else {}

    heat = {"enabled": ["heat"]}
    without = {"methods": "password,token"}
    with_it = "password, token , ec2credential"
    limit = "cannot be held to it"
    return [
        ("heat, nothing set", {**heat}, None),
        ("heat, the methods in a text with spaces", {**heat, **ks(auth={"methods": with_it})}, None),
        ("heat, the methods in a list", {**heat, **ks(auth={"methods": ["password", "token", "ec2credential"]})}, None),
        ("heat, the methods null", {**heat, **ks(auth={"methods": None})}, None),
        ("heat, the methods' section null", {**heat, **ks(auth=None)}, None),
        ("heat, trusts left to a role", {**heat, **ks("role:member")}, None),
        ("heat, members' lasting credentials off", {**heat, **ks(member=False)}, None),
        ("profile full-strict, nothing set", {"profile": "full-strict"}, None),
        ("magnum, nothing set", {"enabled": ["magnum"]}, None),
        ("profile identity, both settings", {"profile": "identity", **ks("!", auth=without)}, None),
        ("profile full-strict but `enabled` without heat, both settings",
         {"profile": "full-strict", "enabled": ["keystone", "horizon"], **ks("!", auth=without)}, None),
        ("heat, trusts refused", {**heat, **ks("!")}, NO_TRUSTS),
        ("heat, trusts refused by \" ! \"", {**heat, **ks(" ! ")}, NO_TRUSTS),
        ("heat added to others, trusts refused", {"enabled": ["keystone", "horizon", "heat"], **ks("!")}, NO_TRUSTS),
        ("heat, trusts refused, ec2credential in the methods", {**heat, **ks("!", auth={"methods": with_it})}, NO_TRUSTS),
        ("profile full-strict, trusts refused", {"profile": "full-strict", **ks("!")}, NO_TRUSTS),
        ("magnum, trusts refused", {"enabled": ["magnum"], **ks("!")}, NO_TRUSTS),
        ("heat, no ec2credential", {**heat, **ks(auth=without)}, NO_EC2),
        ("heat, no ec2credential in a list", {**heat, **ks(auth={"methods": ["password", "token"]})}, NO_EC2),
        ("heat, a method with a longer name", {**heat, **ks(auth={"methods": "password,ec2credentials"})}, NO_EC2),
        ("profile full-strict, no ec2credential", {"profile": "full-strict", **ks(auth=without)}, NO_EC2),
        ("magnum, no ec2credential", {"enabled": ["magnum"], **ks(auth=without)}, NO_EC2),
        ("heat, both settings", {**heat, **ks("!", auth=without)}, NO_TRUSTS),
        ("heat, both settings and a limit", {**heat, KEY: BIG, **ks("!", auth=without)}, limit),
    ]


def run_heat(chart, quiet=False):
    """The labels of the cases of 7 that fail against `chart`; with quiet, no output and only the first one."""
    failed = []
    for label, values, want in heat_cases():
        rc, _, err = helm(chart, values)
        said = [m for m in (NO_TRUSTS, NO_EC2, "cannot be held to it") if m in err]
        ok = rc == 0 if want is None else rc != 0 and said == [want]
        if not ok:
            failed.append(label)
            if quiet:
                return failed
        if not quiet:
            check(f"7 {label}: {'accepted' if want is None else 'refused'}", ok, err or "rendered")
    return failed


tmp = Path(tempfile.mkdtemp())
try:
    print("the charts' defaults:")
    r = subprocess.run([sys.executable, str(GEN), str(ROOT), "--check"], capture_output=True, text=True)
    check("1 files/access-end.json is what hack/gen-access-end.py makes of the charts", r.returncode == 0,
          r.stdout + r.stderr)
    known = json.loads((UMBRELLA / "files/access-end.json").read_text())
    check("1 it holds keystone's token time", known["charts"]["keystone"]["conf"]["keystone"]["token"]["expiration"]
          == TOKEN_DEFAULT, known["charts"]["keystone"])
    for n in ("keystone", "nova"):
        filled = {k for k, v in ((chart_values[n].get("pod") or {}).get("etcSources") or {}).items() if v}
        check(f"1 {n}'s own pod.etcSources add no file the check does not read", not filled, sorted(filled))
    # A copy of what the generator reads, with keystone's default changed.
    planted = tmp / "planted"
    for n in ("keystone", "nova", "openstack"):
        shutil.copytree(ROOT / f"blueprints/{n}/chart", planted / f"blueprints/{n}/chart")
    vf = planted / "blueprints/keystone/chart/values.yaml"
    text = vf.read_text()
    changed = text.replace(f"expiration: {TOKEN_DEFAULT}\n", "expiration: 7200\n", 1)
    check("1 the planted default is made", changed != text)
    vf.write_text(changed)
    r = subprocess.run([sys.executable, str(GEN), str(planted), "--check"], capture_output=True, text=True)
    check("1 a changed chart default is red", r.returncode == 1 and "access-end.json" in r.stdout, r.stdout + r.stderr)
    r = subprocess.run([sys.executable, str(GEN), str(planted)], capture_output=True, text=True)
    pc = stage(planted / "blueprints/openstack/chart", tmp / "planted-umbrella")
    left_out = order(None, (KS + ["token"], {}))
    rc, out, err = helm(pc, {**left_out, KEY: SESSION + 7200})
    check("1 generated again, the calculation follows the changed default",
          r.returncode == 0 and rc == 0 and configmap(out)["longestSeconds"] == str(SESSION + 7200), r.stderr + err)
    rc, out, err = helm(pc, {**left_out, KEY: SESSION + 7199})
    check("1 and refuses one second below", rc != 0 and f"access can last {SESSION + 7200} seconds" in err, err)
    uf = planted / "blueprints/openstack/chart/values.yaml"
    text = uf.read_text()
    changed = text.replace("\n  - name: skyline\n", "\n  - name: planted\n", 1)
    uf.write_text(changed)
    r = subprocess.run([sys.executable, str(GEN), str(planted), "--check"], capture_output=True, text=True)
    check("1 a component the generator does not know fails it", changed != text and r.returncode != 0
          and "planted" in r.stderr, r.stdout + r.stderr)

    print("unset:")
    um = stage(UMBRELLA, tmp / "umbrella")
    for label, values in (("profile identity", {"profile": "identity"}), ("the order with OIDC", oidc),
                          ("with nova", order(None, *NOVA))):
        rc, plain, err = helm(um, values)
        check(f"2 {label}: renders and holds nothing of it", rc == 0 and NAME not in plain, err)
    rc, limited, err = helm(um, order(BIG))
    rc2, plain, _ = helm(um, oidc)
    docs = [[d for d in yaml.safe_load_all(x) if d] for x in (plain, limited)]
    extra = [d for d in docs[1] if d not in docs[0]]
    check("2 set: the ConfigMap is all that is added", rc == rc2 == 0 and all(d in docs[1] for d in docs[0])
          and [d["metadata"]["name"] for d in extra] == [NAME], err or [d["metadata"]["name"] for d in extra])
    check("2 the ConfigMap says what is not counted, per selected component",
          rc == 0 and "keystone: " in extra[0]["data"]["notCounted"] and "nova: " not in extra[0]["data"]["notCounted"],
          extra)
    rc, out, err = helm(um, order(None, *NOVA), ("--set", f"{KEY}={SESSION + TOKEN + 300}"))
    check("3 the limit as an integer (--set)", rc == 0, err)
    ints = ("--set", f"{KEY}={SESSION + 1800 + 299}", "--set", "componentValues.keystone.conf.keystone.token.expiration=1800",
            "--set", "componentValues.nova.conf.nova.consoleauth.token_ttl=300")
    rc, out, err = helm(um, order(None, *NOVA), ints)
    check("3 every time as an integer (--set): refused one second below",
          rc != 0 and f"access can last {SESSION + 1800 + 300} seconds" in err, err)
    for value in (0, -5, 1.5, "3600", "soon"):
        rc, out, err = helm(um, order(value))
        check(f"3 {KEY} {value!r} is refused", rc != 0 and KEY in err, err)

    print("the cases:")
    run_cases(um)

    print("what runs:")
    values = order(BIG, NOVA[0], (CONSOLE, {"enforce_session_timeout": "yes"}), (KS + ["token"], {}))
    base = umbrella_spec.specs(str(ROOT), {k: v for k, v in values.items() if k != KEY})
    spec = umbrella_spec.specs(str(ROOT), values)
    check("5 only keystone's and nova's specs change", {n for n in spec if spec[n] != base.get(n)} == {"keystone", "nova"},
          sorted(n for n in spec if spec[n] != base.get(n)))
    want = {"keystone": ("keystone.conf", "token", {"expiration": str(TOKEN_DEFAULT)}),
            "nova": ("nova.conf", "consoleauth", {"enforce_session_timeout": "true", "token_ttl": "600"})}
    for n, (file, section, options) in want.items():
        chart = stage(ROOT / f"blueprints/{n}/chart", tmp / n)
        s = copy.deepcopy(spec[n])
        s.pop("images", None)  # the order's own image: which repositories render is another gate's
        rc, out, err = helm(chart, s)
        seen = []
        for d in (yaml.safe_load_all(out) if rc == 0 else []):
            if isinstance(d, dict) and d.get("kind") == "Secret" and file in (d.get("data") or {}):
                conf = base64.b64decode(d["data"][file]).decode()
                m = re.search(r"(?ms)^\[" + section + r"\]\n(.*?)(?=^\[|\Z)", conf)
                lines = dict(x.split(" = ", 1) for x in (m.group(1) if m else "").splitlines() if " = " in x)
                seen.append({k: lines.get(k, "").lower() for k in options})
        check(f"5 {n}'s {file} has the times the limit was checked with", seen and all(x == options for x in seen),
              err or seen)

    def consoleauth(chart, values):
        """[consoleauth] of each nova.conf `chart` renders with these values"""
        rc, out, err = helm(chart, values)
        found = []
        for d in (yaml.safe_load_all(out) if rc == 0 else []):
            if isinstance(d, dict) and d.get("kind") == "Secret" and "nova.conf" in (d.get("data") or {}):
                conf = base64.b64decode(d["data"]["nova.conf"]).decode()
                m = re.search(r"(?ms)^\[consoleauth\]\n(.*?)(?=^\[|\Z)", conf)
                found.append({k: v.lower() for k, v in (x.split(" = ", 1) for x in (m.group(1) if m else "").splitlines()
                                                        if " = " in x)})
        return found or err

    on = {"enforce_session_timeout": "true"}
    for label, extra, want_section in (("by default", (), on),
                                       ("switched off", ((CONSOLE, {"enforce_session_timeout": False}),),
                                        {"enforce_session_timeout": "false"})):
        s = copy.deepcopy(umbrella_spec.specs(str(ROOT), order(None, NOVA[0], *extra))["nova"])
        s.pop("images", None)
        seen = consoleauth(tmp / "nova", s)
        check(f"5 server consoles {label}: nova.conf has {want_section}",
              isinstance(seen, list) and all(x == want_section for x in seen), seen)
    bare = stage(ROOT / "blueprints/nova/chart", tmp / "nova-without-default")
    text = (bare / "values.yaml").read_text()
    changed = text.replace("      enforce_session_timeout: true\n", "      enforce_session_timeout: false\n", 1)
    (bare / "values.yaml").write_text(changed)
    s = copy.deepcopy(umbrella_spec.specs(str(ROOT), order(None, NOVA[0]))["nova"])
    s.pop("images", None)
    seen = consoleauth(bare, s)
    check("5 planted: a nova chart that does not close consoles by default is seen",
          changed != text and isinstance(seen, list) and any(x != on for x in seen), seen)

    def policy(values):
        """policy.yaml of the keystone chart with these values, or None"""
        rc, out, err = helm(tmp / "keystone", values)
        for d in (yaml.safe_load_all(out) if rc == 0 else []):
            if isinstance(d, dict) and d.get("kind") == "Secret" and "policy.yaml" in (d.get("data") or {}):
                return yaml.safe_load(base64.b64decode(d["data"]["policy.yaml"]))
        return None

    member = policy({"oidc": {"memberLastingCredentials": False}})
    check("5 memberRules are the rules of keystone's oidc.memberLastingCredentials", member and member == known["memberRules"],
          member)
    s = copy.deepcopy(umbrella_spec.specs(str(ROOT), order(BIG, *MEMBERS_OFF))["keystone"])
    s.pop("images", None)
    got = policy(s)
    check("5 the setting with a limit: policy.yaml has its rules, and \"!\" for trusts", got == {**known["memberRules"], **TRUST}, got)
    s["oidc"].pop("memberLastingCredentials")
    got = policy(s)
    check("5 the same from a chart without the setting", got == {**known["memberRules"], **TRUST}, got)
    s = umbrella_spec.specs(str(ROOT), order(BIG))["keystone"]
    check("5 every rule \"!\": the limit adds no rule", s["conf"]["policy"] == oidc["componentValues"]["keystone"]["conf"]["policy"],
          s["conf"]["policy"])
    for label, values, want_text in (("with the setting", order(BIG, *MEMBERS_OFF), True), ("with every rule \"!\"", order(BIG), False)):
        rc, out, err = helm(um, values)
        said = "what administrators make" in (configmap(out) or {}).get("notCounted", "") if rc == 0 else None
        check(f"5 {label}: administrators' own credentials are {'' if want_text else 'not '}named as not counted", said is want_text, err)

    print("wrong templates:")
    tpl = (UMBRELLA / "templates/_access-end.tpl").read_text()
    mutants = {
        "one second over passes": ("{{- if gt $worst (int64 $limit) -}}", "{{- if gt $worst (add (int64 $limit) 1) -}}"),
        "exactly at the limit is refused": ("{{- if gt $worst (int64 $limit) -}}", "{{- if ge $worst (int64 $limit) -}}"),
        "the console is not counted": ("(int64 $tokenS) (int64 $consoleS) -}}", "(int64 $tokenS) -}}"),
        "the session is not counted": ("add (int64 $session.seconds) ", "add "),
        "an unset session time counts as none": ("{{- if gt (int64 $default) $max -}}", "{{- if false -}}"),
        "problems are dropped": ("{{- if $problems -}}", "{{- if false -}}"),
        "the rules are not read": ("{{- if $open -}}", "{{- if false -}}"),
        "the setting covers trusts": ('{{- if not (include "osh.keystone.trustsRefused" (list $ko $kd)) -}}',
                                      '{{- if and (not (include "osh.keystone.trustsRefused" (list $ko $kd))) (include "osh.accessEnd.get" '
                                      '(list $ko $kd "oidc.memberLastingCredentials") | fromJson).value -}}'),
        "the setting is taken as false": ('and (kindIs "bool" $setting.value) (not $setting.value)', "true"),
        "the setting is not read": ('and (kindIs "bool" $setting.value) (not $setting.value)', "false"),
        "a rule in conf.policy that wins is overlooked": ("{{- if $wins -}}", "{{- if false -}}"),
        "heat passes": ('{{- if has "heat" $sel -}}', "{{- if false -}}"),
        "any console limit passes": ('(list "true" "1" "yes" "on")', '(list "true" "1" "yes" "on" "false")'),
    }
    for label, (old, new) in mutants.items():
        m = tmp / ("m-" + re.sub(r"\W+", "-", label))
        shutil.copytree(um, m)
        (m / "templates/_access-end.tpl").write_text(tpl.replace(old, new))
        made = tpl.count(old) == 1
        check(f"6 {label}: a case fails", made and bool(run_cases(m, quiet=True)), "the text to change is not there once"
              if not made else "every case passed")

    print("heat:")
    hm = tmp / "orderable"
    shutil.copytree(um, hm)
    umbrella_spec.orderable_copy(str(hm))
    run_heat(hm)
    print("wrong checks of heat:")
    mutants = {
        "the check is not called": ("compositions.yaml", '{{- include "osh.requireHeatWorks" (list $ $sel) -}}', ""),
        "refused trusts pass": ("_access-end.tpl",
                                '{{- if include "osh.keystone.trustsRefused" (list $ko $known.charts.keystone) -}}', "{{- if false -}}"),
        "missing ec2credential passes": ("_access-end.tpl", '{{- if and $methods.valid (not (has "ec2credential" $methods.names)) -}}',
                                         "{{- if false -}}"),
        "orders without heat are refused too": ("_access-end.tpl", '{{- if and (has "heat" (index . 1)) (not', "{{- if and true (not"),
        "only a listed heat counts": ("_access-end.tpl", '{{- if and (has "heat" (index . 1)) (not',
                                      '{{- if and (has "heat" ($top.Values.enabled | default list)) (not'),
        "only a profile's heat counts": ("_access-end.tpl", '{{- if and (has "heat" (index . 1)) (not',
                                         '{{- if and (has "heat" (index . 1)) (not $top.Values.enabled) (not'),
        "the setting refuses trusts": ("_access-end.tpl", '{{- if eq (toString $trust.value | trim) "!" -}}',
                                       '{{- if or (eq (toString $trust.value | trim) "!") (not (include "osh.accessEnd.get" '
                                       '(list (index . 0) (index . 1) "oidc.memberLastingCredentials") | fromJson).value) -}}'),
        "methods left out count as none": ("_access-end.tpl", "ternary $m.value (index . 2) $set", 'ternary $m.value "" $set'),
        "a null section is read as a text": ("_access-end.tpl", '(eq $m.from "none") $m.broken ', '(eq $m.from "none") '),
        "a list is not read": ("_access-end.tpl", '{{- $valid := kindIs "slice" $listed -}}',
                               '{{- $valid := and (kindIs "slice" $listed) (not (kindIs "slice" $m.value)) -}}'),
        "spaces are kept": ("_access-end.tpl", "append $names (toString . | trim)", "append $names (toString .)"),
    }
    for label, (file, old, new) in mutants.items():
        m = tmp / ("h-" + re.sub(r"\W+", "-", label))
        shutil.copytree(hm, m)
        text = (m / "templates" / file).read_text()
        (m / "templates" / file).write_text(text.replace(old, new))
        made = text.count(old) == 1
        check(f"7 {label}: a case fails", made and bool(run_heat(m, quiet=True)), "the text to change is not there once"
              if not made else "every case passed")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if bad:
    print(f"\nFAIL: {len(bad)} check(s)")
    for b in bad:
        print("  - " + b)
    sys.exit(1)
print("\nOK")
