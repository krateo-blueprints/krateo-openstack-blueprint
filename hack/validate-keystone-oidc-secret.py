#!/usr/bin/env python3
"""Keystone's OIDC secrets come from Kubernetes Secrets, never from values.

mod_auth_openidc has two secrets: OIDCClientSecret, the client's credential at the identity
provider, and OIDCCryptoPassphrase, the key it encrypts its state and session cookies with. The
keystone chart's Apache config is free-form (conf.wsgi_keystone), so before this gate a deployer
configuring OIDC federation wrote both into values, and values reach the Composition CR in
plaintext: anyone who can read the CR could read Keystone's client secret, and decrypt or forge
its cookies.

The chart now owns both directives. oidc.clientSecretRef and oidc.cryptoPassphraseRef name
Secrets; keystone-api gets OIDC_CLIENT_SECRET and OIDC_CRYPTO_PASSPHRASE from them, and the chart
renders `OIDCClientSecret ${OIDC_CLIENT_SECRET}` and `OIDCCryptoPassphrase
${OIDC_CRYPTO_PASSPHRASE}` in its own file under conf.software.apache2.conf_dir. Apache resolves
them from the process environment at startup. Measured in
ghcr.io/krateo-blueprints/keystone-oidc:2025.1-ubuntu_jammy (mod_auth_openidc 2.4.11) and again in
:2026.1-ubuntu_noble (2.4.15.1, keystone 29.1.1): a real code flow's token request carried the client
secret's value, and a state cookie made under one passphrase was rejected under another. Either directive in the free-form config is refused at render time, and so is OIDC without
a passphrase: mod_auth_openidc 2.4.11 refuses to start without one, and `apache2 -t` does not
notice.

This gate renders the keystone chart and checks:
  - every values source a deployer gets from this repo (the chart defaults, the Keystone
    Compositions under examples/, the umbrella's componentValues.keystone) renders, and every
    such directive it renders is the env reference;
  - every hack/tests/keystone_oidc/enabled-*.yaml renders one chart-owned directive per reference
    it sets, mounts the chart-owned file under the Apache conf dir, and wires each env var from the
    Secret the reference names (non-optional, no literal value); together they cover both secrets;
  - every literal-*.yaml (a secret written into the free-form config) is refused for that reason,
    and both directives have such a fixture;
  - every missing-passphrase-*.yaml (OIDC without oidc.cryptoPassphraseRef) is refused;
  - every missing-remote-id-*.yaml (OIDC without conf.keystone.openid.remote_id_attribute) is
    refused: Keystone's validate_idp returns before comparing the token's issuer with the
    identity provider's remote_ids when that is unset, so remote_ids would constrain nothing;
  - every federation-remote-id-*.yaml (remote_id_attribute in [federation], Keystone's fallback)
    is refused, so [openid] is the one place that setting lives;
  - every enabled-*.yaml renders keystone.conf with [openid] remote_id_attribute as it set it;
  - every enabled-*.yaml that sets oidc.caBundleRef renders exactly one chart-owned
    `OIDCCABundlePath /etc/keystone/oidc-ca/<key>`, mounts the named ConfigMap or Secret (that kind,
    that name, only that key) read-only at /etc/keystone/oidc-ca as a whole volume, not subPath,
    so a rotated certificate reaches the pod; both kinds must be covered;
  - every free-form-ca-path-*.yaml (OIDCCABundlePath in the free-form config) is refused, and a
    half oidc.caBundleRef or a kind other than ConfigMap/Secret is refused;
  - half a reference (a name without a key) is refused, for each reference;
  - every ref-without-oidc-*.yaml (oidc.cryptoPassphraseRef or oidc.caBundleRef with OIDC not
    configured) is refused: the chart would render a mod_auth_openidc directive that Apache refuses
    without the module, and keystone-api crash-loops (#237);
  - every without-apache-*.yaml (OIDC, a federated method or remote_id_attribute, with Keystone under uWSGI) and every
    openid-without-*.yaml (openid among the methods, no OIDC directive in the Apache config) is refused, and every
    accepted-*.yaml renders;
  - every enabled-*.yaml, also with a conf.wsgi_script of its own, renders a wsgi.py that keeps the reserved names for
    the sign-in module. The rendered file is run on made-up request environments, and again with one part of it broken
    at a time, which must be noticed. What it does in Apache is shown live, not here;
  - what would go around that file, or hide the reserved names from the chart, is refused (REFUSED_CONFIG), and so is a
    remote_id_attribute that names a request header;
  - manifests.certificates, which the chart no longer reads, is refused;
  - an AppArmor profile under pod.mandatory_access_control is refused, not dropped;
  - the refusals an upgrading install can hit (a literal secret, OIDC without a passphrase or
    without remote_id_attribute, remote_id_attribute in [federation]) point
    at docs/configuration.md's "Upgrading an install that already uses OIDC", and that section
    exists.

It fails when a fixture class is missing or no directive is rendered at all: a gate that looked at
nothing has measured nothing.

Usage: hack/validate-keystone-oidc-secret.py [repo-root]
"""
import argparse
import base64
import importlib.util
import json
import re
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("job_hooks", HERE / "validate-job-hooks.py")
job_hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job_hooks)
yaml = job_hooks.yaml

OWNED_KEY = "oidc-secrets.conf"
# The upgrade path for installs that wrote the secrets into values before the chart owned them.
# Every refusal an upgrading install can hit must point here, and the heading must exist.
UPGRADE_DOC = "docs/configuration.md"
UPGRADE_HEADING = "Upgrading an install that already uses OIDC"
UPGRADE_POINTER = f'See {UPGRADE_DOC}, section "{UPGRADE_HEADING}"'
# directive -> (values reference under oidc, env var)
DIRECTIVES = {
    "OIDCClientSecret": ("clientSecretRef", "OIDC_CLIENT_SECRET"),
    "OIDCCryptoPassphrase": ("cryptoPassphraseRef", "OIDC_CRYPTO_PASSPHRASE"),
}


def env_form(directive):
    return "${%s}" % DIRECTIVES[directive][1]


def pattern(directive):
    return re.compile(r"^[ \t]*%s(?:[ \t]+(.*?))?[ \t]*$" % directive, re.IGNORECASE | re.MULTILINE)


def config_texts(docs):
    """(where, text) for every ConfigMap and Secret data entry, Secrets base64-decoded."""
    out = []
    for d in docs:
        kind = d.get("kind")
        if kind not in ("ConfigMap", "Secret"):
            continue
        name = (d.get("metadata") or {}).get("name", "?")
        for key, val in (d.get("data") or {}).items():
            text = str(val)
            if kind == "Secret":
                try:
                    text = base64.b64decode(text).decode("utf-8", "replace")
                except Exception:
                    pass
            out.append((f"{kind}/{name} {key}", text))
        for key, val in (d.get("stringData") or {}).items():
            out.append((f"{kind}/{name} {key}", str(val)))
    return out


def directives(docs):
    """(directive, where, value) for every secret directive in rendered config."""
    found = []
    for where, text in config_texts(docs):
        for directive in DIRECTIVES:
            for m in pattern(directive).finditer(text):
                found.append((directive, where, (m.group(1) or "").strip().strip('"').strip("'")))
    return found


def literal_findings(source, found):
    """Every directive whose value is anything but its env reference (value redacted)."""
    return [f"{source}: {where}: {d} has a literal value ({len(v)} chars, not printed)"
            for d, where, v in found if v != env_form(d)]


def ini_value(text, group, option):
    """The value of `option` in `[group]` of an oslo ini text, or None."""
    current = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1].strip()
        elif current == group and "=" in s and not s.startswith(("#", ";")):
            k, v = s.split("=", 1)
            if k.strip() == option:
                return v.strip()
    return None


def keystone_conf(docs):
    return [text for where, text in config_texts(docs) if where.endswith(" keystone.conf")]


def api_container(docs):
    for d in docs:
        if d.get("kind") == "Deployment" and d["metadata"]["name"].endswith("keystone-api"):
            for c in d["spec"]["template"]["spec"]["containers"]:
                if c["name"] == "keystone-api":
                    return c
    return None


OWN_SCRIPT = "from keystone.server import wsgi\n\n\ndef application(environ, start_response):\n    return wsgi.initialize_public_application()(environ, start_response)"
SCRIPT_LINE = "WSGIScriptAlias / /var/www/cgi-bin/keystone/wsgi.py"
PREFIX_LINE = 'OIDCClaimPrefix "OIDC-"'
# (what, line of enabled-values.yaml, what it becomes, words of the refusal)
REFUSED_CONFIG = [
    ("another script", SCRIPT_LINE, "WSGIScriptAlias / /var/lib/openstack/bin/keystone-wsgi-public", ["the chart's own script"]),
    ("another script for one address", SCRIPT_LINE, SCRIPT_LINE + "\nWSGIScriptAlias /v3/auth /srv/other.py", ["the chart's own script"]),
    ("another script by pattern", SCRIPT_LINE, 'WSGIScriptAliasMatch "^/v3" /srv/wsgi.py', ["the chart's own script"]),
    ("another script on a continued line", SCRIPT_LINE, "WSGIScriptAlias / \\\n/srv/wsgi.py", ["the chart's own script"]),
    ("another object of the script", SCRIPT_LINE, SCRIPT_LINE + " callable-object=app", ["the chart's own script"]),
    ("another object for all", SCRIPT_LINE, SCRIPT_LINE + "\nWSGICallableObject app", ["the chart's own script"]),
    ("a handler script", SCRIPT_LINE, SCRIPT_LINE + "\nWSGIHandlerScript h /srv/h.py", ["the chart's own script"]),
    ("a script that chooses the object", SCRIPT_LINE, SCRIPT_LINE + "\nWSGIDispatchScript /srv/d.py", ["the chart's own script"]),
    ("a directive in quotes", SCRIPT_LINE, SCRIPT_LINE + '\n"WSGICallableObject" app', ["the chart's own script"]),
    ("a handler", SCRIPT_LINE, SCRIPT_LINE + "\nAddHandler wsgi-script .py", ["the chart's own script"]),
    ("a part of the config in another file", SCRIPT_LINE, SCRIPT_LINE + "\nIncludeOptional /etc/apache2/more/*.conf", ["the chart's own script"]),
    ("claims as headers only", PREFIX_LINE, PREFIX_LINE + "\nOIDCPassClaimsAs headers", ["OIDCPassClaimsAs both"]),
    ("claims as headers only, in quotes, with an encoding", PREFIX_LINE, PREFIX_LINE + '\noidcpassclaimsas "headers" latin1', ["OIDCPassClaimsAs both"]),
    ("no claims", PREFIX_LINE, PREFIX_LINE + "\nOIDCPassClaimsAs none", ["OIDCPassClaimsAs both"]),
    ("an empty prefix", PREFIX_LINE, 'OIDCClaimPrefix ""', ["write OIDCClaimPrefix with a prefix"]),
    ("no prefix", PREFIX_LINE, "OIDCClaimPrefix", ["write OIDCClaimPrefix with a prefix"]),
    ("a prefix in single quotes", PREFIX_LINE, "OIDCClaimPrefix 'CLAIM-'", ["write OIDCClaimPrefix with a prefix"]),
    ("a prefix from a variable", PREFIX_LINE, 'OIDCClaimPrefix "${P}"', ["write OIDCClaimPrefix with a prefix"]),
    ("a prefix Keystone needs itself", PREFIX_LINE, 'OIDCClaimPrefix "X-"', ["Keystone needs a header among them"]),
    ("a prefix that looks like a header", PREFIX_LINE, "OIDCClaimPrefix HTTP_OIDC_", ["Keystone needs a header among them"]),
]


def run_wsgi(text, environ):
    """What Keystone receives when the rendered wsgi.py serves a request with these variables, and the answer."""
    got = []

    def keystone_app(env, _start_response):
        got.append(dict(env))
        return [b"answer"]

    server = types.ModuleType("keystone.server")
    server.wsgi = types.SimpleNamespace(initialize_public_application=lambda: keystone_app)
    fakes = {"keystone": types.ModuleType("keystone"), "keystone.server": server}
    old = {k: sys.modules.get(k) for k in fakes}
    sys.modules.update(fakes)
    try:
        ns = {"__name__": "_mod_wsgi_"}
        exec(compile(text, "wsgi.py", "exec"), ns)
        answer = ns["application"](dict(environ), lambda *_: None)
    finally:
        for k, v in old.items():
            sys.modules.pop(k)
            if v is not None:
                sys.modules[k] = v
    if len(got) != 1 or answer != [b"answer"]:
        raise RuntimeError(f"Keystone was called {len(got)} times, answer {answer!r}")
    return got[0]


def header(name):
    """The variable in which WSGI gives a request header."""
    return "HTTP_" + name.upper().replace("-", "_")


def wsgi_findings(text, prefixes):
    """Every reserved name that reaches Keystone, and every other variable that does not. Empty is good."""
    plain = {"REQUEST_METHOD": "GET", "PATH_INFO": "/v3", "QUERY_STRING": "", "REMOTE_ADDR": "192.0.2.1", "wsgi.url_scheme": "http",
             "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": "2"}
    for n in ("Host", "X-Auth-Token", "X-Subject-Token", "X-Forwarded-Proto", "OpenStack-Identity-Access-Rules", "Authorization", "Accept",
              "Cookie", "Referer", "User-Agent", "X-OIDC-iss", "Claims"):
        plain[header(n)] = "kept"
    module = {p + c: "from the module" for p in prefixes for c in ("iss", "sub", "groups", "preferred_username")}
    module.update(REMOTE_USER="from the module", AUTH_TYPE="openid-connect")
    every = list(dict.fromkeys(list(prefixes) + ["OIDC-", "OIDC_CLAIM_"]))
    forged = {header(p + c): v for p in every for c, v in (("iss", "made up"), ("sub", "made up, made up"), ("groups", ""), ("Preferred-Username", "x"), ("", "x"))}
    out = []
    for what, sent in (("a probe", plain), ("a sign-in", {**plain, **module}), ("made-up names", {**plain, **forged}),
                       ("a sign-in and made-up names", {**forged, **plain, **module}),
                       ("made-up names at the token address", {**plain, **forged, "REQUEST_METHOD": "POST", "PATH_INFO": "/v3/auth/tokens"}),
                       ("made-up names at the command-line address",
                        {**plain, **forged, "PATH_INFO": "/v3/OS-FEDERATION/identity_providers/a/protocols/openid/auth"})):
        try:
            got = run_wsgi(text, sent)
        except Exception as e:  # noqa: BLE001
            return [f"wsgi.py does not serve {what}: {type(e).__name__}: {e}"]
        want = {k: v for k, v in sent.items() if k not in forged}
        if got != want:
            out.append(f"{what}: reserved names that reach Keystone: {sorted(set(got) - set(want))}; names it misses: {sorted(set(want) - set(got))}")
    return out


def wsgi_self_test(text, prefixes):
    """One part of a good wsgi.py broken at a time. Returns what went unnoticed."""
    names = re.search(r"(?m)^application = ReservedNames\(application, (\[.*\])\)$", text)
    if not names:
        return ["the chart's last line of wsgi.py is not found, so nothing was broken"]
    listed = json.loads(names.group(1))
    planted = [("the wrapper is not applied", names.group(0), ""),
               ("nothing is taken out", "del environ[name]", "pass"),
               ("only the first name is taken out", "                del environ[name]\n", "                del environ[name]\n                break\n"),
               ("the module's own variables are taken out too", ".startswith(self.names)", ".startswith(self.names + ('OIDC_', 'CLAIM_'))"),
               ("every header is taken out", ".startswith(self.names)", ".startswith('HTTP_')"),
               ("only names with a value are taken out", "if name.upper()", "if environ[name] and name.upper()")]
    planted += [(f"{n} is not reserved", names.group(1), json.dumps([x for x in listed if x != n] or ["HTTP_NOTHING_"])) for n in listed]
    out = []
    for what, old, new in planted:
        if text.count(old) != 1:
            out.append(f"'{what}': the text to change is there {text.count(old)} times")
        elif not wsgi_findings(text.replace(old, new), prefixes):
            out.append(f"not noticed: {what}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", default=".")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    chart = root / "blueprints" / "keystone" / "chart"
    toolkit = root / "charts" / "helm-toolkit"
    tests = root / "hack" / "tests" / "keystone_oidc"
    if not (chart / "Chart.yaml").is_file():
        print(f"FAIL: no keystone chart at {chart} -- nothing was measured")
        return 1
    values = yaml.safe_load((chart / "values.yaml").read_text()) or {}
    conf_dir = (((values.get("conf") or {}).get("software") or {}).get("apache2") or {}).get("conf_dir")

    enabled = sorted(tests.glob("enabled-*.yaml"))
    literal = sorted(tests.glob("literal-*.yaml"))
    missing = sorted(tests.glob("missing-passphrase-*.yaml"))
    no_remote_id = sorted(tests.glob("missing-remote-id-*.yaml"))
    federation_remote_id = sorted(tests.glob("federation-remote-id-*.yaml"))
    literal_ca = sorted(tests.glob("free-form-ca-path-*.yaml"))
    ref_without_oidc = sorted(tests.glob("ref-without-oidc-*.yaml"))
    no_apache = sorted(tests.glob("without-apache-*.yaml"))
    no_directive = sorted(tests.glob("openid-without-*.yaml"))
    accepted = sorted(tests.glob("accepted-*.yaml"))
    rel = tests.relative_to(root) if tests.is_relative_to(root) else tests
    for files, what in ((enabled, "enabled-*.yaml: the chart-owned directives were never rendered"),
                        (literal, "literal-*.yaml: the refusal was never exercised"),
                        (missing, "missing-passphrase-*.yaml: OIDC without a passphrase was never tried"),
                        (no_remote_id, "missing-remote-id-*.yaml: OIDC without remote_id_attribute was never tried"),
                        (federation_remote_id, "federation-remote-id-*.yaml: [federation] remote_id_attribute was never tried"),
                        (literal_ca, "free-form-ca-path-*.yaml: OIDCCABundlePath in the free-form config was never tried"),
                        (ref_without_oidc, "ref-without-oidc-*.yaml: an OIDC reference without OIDC configured was never tried"),
                        (no_apache, "without-apache-*.yaml: federation with Keystone under uWSGI was never tried"),
                        (no_directive, "openid-without-*.yaml: openid without an OIDC directive was never tried"),
                        (accepted, "accepted-*.yaml: the refusals were never seen to let something pass")):
        if not files:
            print(f"FAIL: no {rel}/{what} -- nothing was measured")
            return 1

    failures, rendered_directives = [], 0
    covered_enabled, covered_literal, covered_ca, covered_rules = set(), set(), set(), set()
    doc = root / UPGRADE_DOC
    if not doc.is_file() or f"\n## {UPGRADE_HEADING}\n" not in doc.read_text():
        failures.append(f"{UPGRADE_DOC} has no '## {UPGRADE_HEADING}' section, which every refusal "
                        "an upgrading install can hit points at")

    with tempfile.TemporaryDirectory() as td:
        work = Path(td)

        def render(extra):
            return job_hooks.render(chart, toolkit, "keystone", work / "r", extra)

        def values_file(name, data):
            p = work / name
            p.write_text(yaml.safe_dump(data, sort_keys=False))
            return p

        def refused(source, extra, must_mention):
            """Expect the render to fail with a message naming every string in must_mention."""
            nonlocal rendered_directives
            try:
                docs = render(extra)
            except Exception as e:
                missing_words = [w for w in must_mention if w not in str(e)]
                if missing_words:
                    failures.append(f"{source}: failed to render, but not for the expected reason "
                                    f"(no {missing_words} in): {str(e)[-300:]}")
                    print(f"FAIL {source}: refused for another reason")
                else:
                    print(f"OK   {source}: refused at render")
                return
            found = directives(docs)
            rendered_directives += len(found)
            failures.append(f"{source}: rendered instead of being refused")
            failures.extend(literal_findings(source, found))
            print(f"FAIL {source}: rendered")

        # Values sources a deployer gets from this repo.
        sources = [("chart defaults", [])]
        for ex in sorted((root / "examples").glob("*.yaml")):
            for i, d in enumerate(yaml.safe_load_all(ex.read_text())):
                if isinstance(d, dict) and d.get("kind") == "Keystone" and d.get("spec"):
                    p = values_file(f"example-{ex.stem}-{i}.yaml", d["spec"])
                    sources.append((f"{ex.relative_to(root)} (Keystone #{i})", ["-f", str(p)]))
        umbrella = root / "blueprints" / "openstack" / "chart" / "values.yaml"
        if umbrella.is_file():
            cv = ((yaml.safe_load(umbrella.read_text()) or {}).get("componentValues") or {}).get("keystone")
            if cv:
                p = values_file("umbrella-componentValues-keystone.yaml", cv)
                sources.append(("umbrella componentValues.keystone", ["-f", str(p)]))
        for source, extra in sources:
            try:
                docs = render(extra)
            except Exception as e:
                failures.append(f"{source}: did not render: {str(e)[-300:]}")
                continue
            found = directives(docs)
            rendered_directives += len(found)
            bad = literal_findings(source, found)
            failures += bad
            print(f"{'FAIL' if bad else 'OK  '} {source}: {len(found)} secret directive(s)")

        # The chart-owned directives, rendered from Secret references.
        for f in enabled:
            source = str(f.relative_to(root))
            fixture = yaml.safe_load(f.read_text()) or {}
            oidc = fixture.get("oidc") or {}
            want_rid = ((((fixture.get("conf") or {}).get("keystone") or {}).get("openid") or {})
                        .get("remote_id_attribute"))
            try:
                docs = render(["-f", str(f)])
            except Exception as e:
                failures.append(f"{source}: did not render: {str(e)[-300:]}")
                continue
            found = directives(docs)
            rendered_directives += len(found)
            bad = literal_findings(source, found)
            outside = [f"{d} in {w}" for d, w, _ in found if not w.endswith(f" {OWNED_KEY}")]
            if outside:
                bad.append(f"{source}: secret directive outside the chart-owned file: {outside}")
            c = api_container(docs)
            if c is None:
                bad.append(f"{source}: no keystone-api container rendered")
            set_refs = []
            for directive, (refkey, env) in DIRECTIVES.items():
                ref = oidc.get(refkey) or {}
                if not (ref.get("name") and ref.get("key")):
                    continue
                set_refs.append(directive)
                owned = [w for d, w, v in found
                         if d == directive and w.endswith(f" {OWNED_KEY}") and v == env_form(directive)]
                if len(owned) != 1:
                    bad.append(f"{source}: expected exactly one chart-owned `{directive} "
                               f"{env_form(directive)}` in {OWNED_KEY}, found {len(owned)} -- the "
                               f"chart did not render it from oidc.{refkey}")
                if c is not None:
                    envs = [e for e in (c.get("env") or []) if e.get("name") == env]
                    if len(envs) != 1:
                        bad.append(f"{source}: keystone-api has {len(envs)} {env} env entries, want 1")
                    else:
                        e = envs[0]
                        sk = (e.get("valueFrom") or {}).get("secretKeyRef") or {}
                        if "value" in e:
                            bad.append(f"{source}: {env} carries a literal value")
                        if sk.get("name") != ref.get("name") or sk.get("key") != ref.get("key"):
                            bad.append(f"{source}: {env} is not read from Secret {ref.get('name')!r} "
                                       f"key {ref.get('key')!r} (got {sk})")
                        if sk.get("optional"):
                            bad.append(f"{source}: {env}'s secretKeyRef is optional: without the "
                                       f"Secret Apache would use the literal text {env_form(directive)}")
                if not [x for x in bad if source in x]:
                    covered_enabled.add(directive)
            if c is not None and set_refs:
                mounts = [m.get("mountPath") for m in c.get("volumeMounts") or []
                          if m.get("subPath") == OWNED_KEY]
                want = f"{conf_dir}/{OWNED_KEY}"
                if mounts != [want]:
                    bad.append(f"{source}: {OWNED_KEY} is not mounted at {want} (got {mounts})")
            prefixes = re.findall(r'(?m)^[ \t]*OIDCClaimPrefix[ \t]+"?([A-Za-z0-9_-]+)', f.read_text()) or ["OIDC_CLAIM_"]
            own_script = values_file("own-script.yaml", {"conf": {"wsgi_script": OWN_SCRIPT}})
            for which, more in (("conf.wsgi_script of the chart", []), ("its own conf.wsgi_script", ["-f", str(own_script)])):
                texts = [text for where, text in config_texts(render(["-f", str(f), *more]) if more else docs)
                         if where == "ConfigMap/keystone-bin wsgi.py"]
                found_ = wsgi_findings(texts[0], prefixes) if len(texts) == 1 else [f"{len(texts)} files wsgi.py"]
                if not found_:
                    found_ = ["self-test: " + x for x in wsgi_self_test(texts[0], prefixes)]
                    covered_rules.add((which, prefixes[0] == "OIDC-"))
                bad += [f"{source}, {which}: {x}" for x in found_]
            served = [m.get("mountPath") for m in (c or {}).get("volumeMounts") or [] if m.get("subPath") == "wsgi.py"]
            if served != ["/var/www/cgi-bin/keystone/wsgi.py"]:
                bad.append(f"{source}: wsgi.py is mounted at {served}")
            if not set_refs:
                bad.append(f"{source}: sets neither oidc.clientSecretRef nor oidc.cryptoPassphraseRef")
            ca = oidc.get("caBundleRef") or {}
            if ca.get("name") and ca.get("key") and c is not None:
                kind = ca.get("kind") or "ConfigMap"
                path = f"/etc/keystone/oidc-ca/{ca['key']}"
                owned_ca = [where for where, text in config_texts(docs) if where.endswith(f" {OWNED_KEY}")
                            for m in re.finditer(r"^[ \t]*OIDCCABundlePath[ \t]+(\S+)[ \t]*$", text, re.M)
                            if m.group(1) == path]
                anywhere = [where for where, text in config_texts(docs)
                            if re.search(r"(?im)^[ \t]*OIDCCABundlePath\b", text)]
                if len(owned_ca) != 1 or len(anywhere) != 1:
                    bad.append(f"{source}: expected exactly one `OIDCCABundlePath {path}`, in {OWNED_KEY} "
                               f"only; found it {len(owned_ca)} time(s) there and OIDCCABundlePath in {anywhere}")
                mounts = [m for m in c.get("volumeMounts") or [] if m.get("mountPath") == "/etc/keystone/oidc-ca"]
                if len(mounts) != 1 or not mounts[0].get("readOnly") or mounts[0].get("subPath"):
                    bad.append(f"{source}: /etc/keystone/oidc-ca must be one read-only whole-volume mount "
                               f"(no subPath, so a rotated certificate reaches the pod); got {mounts}")
                else:
                    vol = [v for d in docs if d.get("kind") == "Deployment" and d["metadata"]["name"].endswith("keystone-api")
                           for v in d["spec"]["template"]["spec"].get("volumes") or [] if v["name"] == mounts[0]["name"]]
                    src = (vol[0].get("secret") if kind == "Secret" else vol[0].get("configMap")) if vol else None
                    got_name = (src or {}).get("secretName" if kind == "Secret" else "name")
                    items = [(i.get("key"), i.get("path")) for i in (src or {}).get("items") or []]
                    if not src or got_name != ca["name"] or items != [(ca["key"], ca["key"])]:
                        bad.append(f"{source}: the CA volume is not {kind} {ca['name']!r} with only key "
                                   f"{ca['key']!r} (got {vol})")
                if not [x for x in bad if source in x]:
                    covered_ca.add(kind)
            confs = keystone_conf(docs)
            got_rid = [ini_value(text, "openid", "remote_id_attribute") for text in confs]
            if not want_rid:
                bad.append(f"{source}: sets no conf.keystone.openid.remote_id_attribute, so it should "
                           "not have rendered at all")
            elif got_rid != [want_rid]:
                bad.append(f"{source}: keystone.conf [openid] remote_id_attribute is {got_rid}, want "
                           f"[{want_rid!r}] -- the issuer check would not be configured")
            failures += bad
            print(f"{'FAIL' if bad else 'OK  '} {source}: chart-owned {', '.join(set_refs) or 'nothing'}")

        # A secret written into the free-form config must be refused, and for that reason.
        for f in literal:
            text = f.read_text()
            named = [d for d in DIRECTIVES if pattern(d).search(text)]
            if len(named) != 1:
                failures.append(f"{f.relative_to(root)}: must write exactly one secret directive, "
                                f"found {named}")
                continue
            covered_literal.add(named[0])
            refused(str(f.relative_to(root)), ["-f", str(f)], [f"carries an {named[0]} directive", UPGRADE_POINTER])

        # OIDC without a passphrase would crash-loop keystone-api, so it must not render.
        for f in missing:
            refused(str(f.relative_to(root)), ["-f", str(f)], ["oidc.cryptoPassphraseRef is not set", UPGRADE_POINTER])

        # OIDC without remote_id_attribute: Keystone would not check the issuer against remote_ids.
        for f in no_remote_id:
            refused(str(f.relative_to(root)), ["-f", str(f)],
                    ["conf.keystone.openid.remote_id_attribute is not set", UPGRADE_POINTER])

        # remote_id_attribute in [federation] is a second source; [openid] is the only one.
        for f in federation_remote_id:
            refused(str(f.relative_to(root)), ["-f", str(f)],
                    ["conf.keystone.federation.remote_id_attribute is set", UPGRADE_POINTER])

        # OIDCCABundlePath in the free-form config: the path and its mount must come from caBundleRef.
        for f in literal_ca:
            refused(str(f.relative_to(root)), ["-f", str(f)], ["carries an OIDCCABundlePath directive"])

        # An OIDC reference with OIDC not configured: the chart would render a mod_auth_openidc
        # directive that Apache refuses without the module, so keystone-api would crash-loop (#237).
        for f in ref_without_oidc:
            refused(str(f.relative_to(root)), ["-f", str(f)], ["is set but OIDC is not configured"])
        for f in no_apache:
            refused(str(f.relative_to(root)), ["-f", str(f)], ["conf.wsgi_keystone is not set"])
        for f in no_directive:
            refused(str(f.relative_to(root)), ["-f", str(f)], ["conf.wsgi_keystone holds no OIDC directive"])
        for f in accepted:
            try:
                render(["-f", str(f)])
                print(f"OK   {f.relative_to(root)}: rendered")
            except Exception as e:
                failures.append(f"{f.relative_to(root)}: does not render: {str(e)[-300:]}")
        # What would go around wsgi.py, or hide the reserved names, and headers named as the issuer's variable.
        good = (tests / "enabled-values.yaml").read_text()
        for n, (what, old, new, words) in enumerate(REFUSED_CONFIG):
            lines = [x for x in good.splitlines() if x.strip() == old]
            if len(lines) != 1:
                failures.append(f"enabled-values.yaml has the line {old!r} {len(lines)} times, so '{what}' was not tried")
                continue
            indent = lines[0][:-len(old)]
            p = work / f"refused-{n}.yaml"
            p.write_text(good.replace(lines[0], "\n".join(indent + x for x in new.split("\n"))))
            refused(f"Apache config with {what}", ["-f", str(p)], words)
        on = ["-f", str(tests / "enabled-values.yaml")]
        for group in ("openid", "mapped"):
            refused(f"a request header as [{group}] remote_id_attribute", on + ["--set", f"conf.keystone.{group}.remote_id_attribute=HTTP_OIDC_ISS"],
                    [f"conf.keystone.{group}.remote_id_attribute is HTTP_OIDC_ISS", UPGRADE_POINTER])
        refused("the same with manifests.secret_etc off", on + ["--set", "conf.keystone.openid.remote_id_attribute=HTTP_OIDC_ISS,manifests.secret_etc=false"],
                ["conf.keystone.openid.remote_id_attribute is HTTP_OIDC_ISS"])
        for method in ("mapped", "saml2", "x509"):
            refused(f"OIDC with the method {method} and no issuer variable for it", on + ["--set", f"conf.keystone.auth.methods=password\\,openid\\,{method}"],
                    [f"conf.keystone.{method}.remote_id_attribute is not set", UPGRADE_POINTER])
        refused("the method x509 without Apache", ["--set", "conf.keystone.auth.methods=password\\,token\\,x509"], ["conf.wsgi_keystone is not set"])
        refused("[mapped] remote_id_attribute without Apache", ["--set", "conf.keystone.mapped.remote_id_attribute=OIDC-iss"], ["conf.wsgi_keystone is not set"])
        refused("manifests.certificates", ["--set", "manifests.certificates=true"], ["manifests.certificates is no longer read"])
        refused("an AppArmor profile under pod.mandatory_access_control",
                ["--set", "pod.mandatory_access_control.type=apparmor",
                 "--set", "pod.mandatory_access_control.keystone-api.keystone-api=runtime/default"],
                ["AppArmor profiles can no longer be set"])
        refused("half oidc.caBundleRef (name, no key)", ["--set", "oidc.caBundleRef.name=keycloak-ca"],
                ["oidc.caBundleRef needs both name and key"])
        refused("oidc.caBundleRef.kind not ConfigMap/Secret (values schema)",
                ["--set", "oidc.caBundleRef.name=keycloak-ca", "--set", "oidc.caBundleRef.key=ca.crt",
                 "--set", "oidc.caBundleRef.kind=PersistentVolumeClaim"], ["/oidc/caBundleRef/kind", "must be one of"])

        # Half a reference configures nothing; it must not render silently.
        for refkey in ("clientSecretRef", "cryptoPassphraseRef"):
            refused(f"half oidc.{refkey} (name, no key)",
                    ["--set", f"oidc.{refkey}.name=some-secret"], [f"oidc.{refkey} needs both name and key"])

    if len(covered_rules) != 4:
        failures.append(f"wsgi.py was not shown to work with each of two scripts and two claim prefixes, only with {sorted(covered_rules)}")
    for kind in ("ConfigMap", "Secret"):
        if kind not in covered_ca:
            failures.append(f"no enabled-*.yaml fixture rendered a correct CA bundle from a {kind}")
    for directive in DIRECTIVES:
        if directive not in covered_enabled:
            failures.append(f"no enabled-*.yaml fixture rendered a correct chart-owned {directive}")
        if directive not in covered_literal:
            failures.append(f"no literal-*.yaml fixture exercises a literal {directive}")
    if rendered_directives == 0:
        print("FAIL: no OIDCClientSecret or OIDCCryptoPassphrase rendered anywhere -- nothing was measured")
        return 1
    for f in failures:
        print(f"FAIL {f}")
    if failures:
        print(f"FAIL: {len(failures)} problem(s); Keystone's OIDC secrets must come from "
              "oidc.clientSecretRef and oidc.cryptoPassphraseRef (Secrets), never from values")
        return 1
    print(f"OK: {rendered_directives} secret directive(s) rendered, each an env reference read from a "
          "Secret; literal secrets in values, OIDC without a passphrase or remote_id_attribute, "
          "[federation] remote_id_attribute and half references are refused")
    return 0


if __name__ == "__main__":
    sys.exit(main())
