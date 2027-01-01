#!/usr/bin/env python3
"""barbican has a key-encryption key for its default secret store (#319): without one every POST /v1/secrets answers 500.

    hack/validate-barbican-kek.py [repo-root]

In 2026.1 [simple_crypto_plugin] kek is a secret option with no default ("SimpleCrypto KEK is undefined", then
CryptoPluginNotFound), so the "well-known default" the chart used to describe is gone. Checked, from the umbrella's own
credential item for it and the barbican chart rendered with exactly the reference the umbrella passes:

  1. The umbrella has the item, barbican lists it, and it is a plain Password root: the generator's length, symbols and
     case settings give a 32 character alphanumeric string, whose base64 is a Fernet key (the urlsafe base64 of exactly 32
     bytes). Proved, not assumed: every alphanumeric triple encodes to the same characters in the standard and the
     urlsafe alphabet, and 32 bytes encode to 44 characters that decode back to 32 bytes.
  2. With the reference and the default plugin, barbican renders an ExternalSecret holding `kek = {{ .password | b64enc }}`
     in [simple_crypto_plugin], reading the item's root, and barbican-api and the db-sync Job (the programs that read the
     option) mount it; no ConfigMap or Secret carries a kek.
  3. A kek set in values beside the reference is refused, without printing it: it would replace the generated key and make
     everything stored before unreadable. With conf.simple_crypto_own_kek it is kept and no second key is delivered; that
     switch with a missing, empty or malformed kek is refused, because the generated key would be used without a word.
     Another secret store plugin needs none.
  4. Without a reference and without a kek the chart delivers nothing: the umbrella is what supplies it, which check 2
     measures, so a barbican that renders without a kek source for the default plugin fails there.

Fails when helm or PyYAML is missing.
"""
import base64
import itertools
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
UMB = os.path.join(ROOT, "blueprints", "openstack", "chart")
ITEM = "barbican-simple-crypto-kek"
FILE = "83-simple-crypto-kek.conf"
WANT = "[simple_crypto_plugin]\nkek = {{ .password | b64enc }}\n"
fails = []


def fail(m):
    fails.append(m)


def b64_urlsafe_equals_standard():
    """every 3 alphanumeric bytes encode to the same 4 characters in both alphabets, i.e. no '+' or '/' can appear"""
    alnum = (string.ascii_letters + string.digits).encode()
    for t in itertools.product(alnum, repeat=3):
        enc = base64.b64encode(bytes(t))
        if b"+" in enc or b"/" in enc:
            return False
    return True


def item_checks(uv):
    items = {i["id"]: i for i in (uv.get("credentials") or {}).get("items") or []}
    item = items.get(ITEM)
    if not item:
        fail("the umbrella has no credential item %s" % ITEM)
        return None
    if item.get("generator") or item.get("source") or item.get("retired"):
        fail("%s must be a generated Password root" % ITEM)
    if item.get("path") != "endpoints.key_manager.auth.simple_crypto_kekFrom":
        fail("%s is passed at %r, the chart reads endpoints.key_manager.auth.simple_crypto_kekFrom" % (ITEM, item.get("path")))
    comp = [c for c in uv.get("components") or [] if c["name"] == "barbican"]
    if not comp or ITEM not in (comp[0].get("credentials") or []):
        fail("the umbrella's barbican component does not list %s, so barbican renders without a kek source" % ITEM)
    for c in uv.get("components") or []:
        if c["name"] != "barbican" and ITEM in (c.get("credentials") or []):
            fail("component %s lists %s: only barbican reads it" % (c["name"], ITEM))
    gen = open(os.path.join(UMB, "templates", "credentials.yaml")).read()
    spec = {k: v for k, v in re.findall(r"^  (length|digits|symbols|noUpper|noLower): (\S+)$", gen.split("spec:", 1)[1], re.M)}
    length = int(spec.get("length", "0"))
    if length != 32:
        fail("the Password generator makes %d character values; a Fernet key needs 32 bytes, so this item must set its own length" % length)
    if spec.get("symbols") != "0":
        fail("the Password generator may emit symbols; the root must be alphanumeric for its base64 to be urlsafe")
    if not b64_urlsafe_equals_standard():
        fail("an alphanumeric string can encode to '+' or '/'")
    key = base64.urlsafe_b64encode(b"".join(bytes([c]) for c in (string.ascii_letters + string.digits)[:length].encode()))
    if len(base64.urlsafe_b64decode(key)) != 32:
        fail("the base64 of a %d character root is not 32 bytes" % length)
    return item


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    uv = yaml.safe_load(open(os.path.join(UMB, "values.yaml")))
    item = item_checks(uv)
    ref = {"endpoints": {"key_manager": {"auth": {"simple_crypto_kekFrom": {
        "store": uv["credentials"]["store"], "secret": (item or {}).get("secret", "missing"), "key": (item or {}).get("key", "password")}}}}}
    with tempfile.TemporaryDirectory() as tmp:
        w = os.path.join(tmp, "barbican")
        shutil.copytree(os.path.join(ROOT, "blueprints", "barbican", "chart"), w)
        cy = os.path.join(w, "Chart.yaml")
        ctext = open(cy).read()
        open(cy, "w").write(ctext.replace("CHART_VERSION", "0.0.0-gate"))
        os.makedirs(os.path.join(w, "charts"), exist_ok=True)
        shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(w, "charts", "helm-toolkit"))

        def refused(what, values, want, never=None):
            """the render fails with `want` in its message, and `never` is not printed"""
            vf = os.path.join(tmp, "r.yaml")
            yaml.safe_dump(values, open(vf, "w"))
            r = subprocess.run(["helm", "template", "barbican", w, "--namespace", "openstack", "-f", vf],
                               capture_output=True, text=True)
            if r.returncode == 0 or want not in r.stderr:
                fail("not refused (rc=%d): %s" % (r.returncode, what))
            if never and never in r.stdout + r.stderr:
                fail("the refusal of %s prints the kek" % what)

        def render(values):
            vf = os.path.join(tmp, "v.yaml")
            yaml.safe_dump(values, open(vf, "w"))
            r = subprocess.run(["helm", "template", "barbican", w, "--namespace", "openstack", "-f", vf],
                               capture_output=True, text=True)
            if r.returncode != 0:
                fail("does not render: %s" % r.stderr.strip()[-300:])
                return []
            return [d for d in yaml.safe_load_all(r.stdout) if d]

        def kek_es(docs):
            return [d for d in docs if d.get("kind") == "ExternalSecret" and d["metadata"]["name"] == "barbican-simple-crypto-kek"]

        def text(d):
            out = []
            for v in (d.get("data") or {}).values():
                try:
                    out.append(base64.b64decode(v).decode())
                except Exception:
                    out.append(str(v))
            out += [str(v) for v in (d.get("stringData") or {}).values()]
            return "\n".join(out)

        def readers(docs):
            """workload kinds whose pod mounts the barbican config and the drop-in"""
            got, miss = set(), set()
            for d in docs:
                spec = (((d.get("spec") or {}).get("template") or {}).get("spec") or {})
                if d.get("kind") not in ("Deployment", "Job"):
                    continue
                vols = {v["name"]: v for v in spec.get("volumes") or []}
                cm = any((v.get("secret") or {}).get("secretName") == "barbican-etc" for v in vols.values())
                dropin = any(s.get("secret", {}).get("name") == "barbican-simple-crypto-kek"
                             for v in vols.values() for s in (v.get("projected") or {}).get("sources") or [])
                dropin = dropin or any((v.get("secret") or {}).get("secretName") == "barbican-simple-crypto-kek" for v in vols.values())
                if cm or dropin:
                    (got if dropin else miss).add("%s/%s" % (d["kind"], d["metadata"]["name"]))
            return got, miss

        docs = render(ref)
        es = kek_es(docs)
        if len(es) != 1:
            fail("with the reference and the default plugin barbican renders %d ExternalSecret(s) barbican-simple-crypto-kek, want 1" % len(es))
        else:
            data = es[0]["spec"]["target"]["template"]["data"]
            if data != {FILE: WANT}:
                fail("the drop-in holds %r, want %r" % (data, {FILE: WANT}))
            rr = [(e.get("remoteRef") or {}).get("key") for e in es[0]["spec"].get("data") or []]
            if rr != [(item or {}).get("secret")]:
                fail("the drop-in reads %s, want the root %s" % (rr, (item or {}).get("secret")))
        got, miss = readers(docs)
        for need in ("Deployment/barbican-api", "Job/barbican-db-sync"):
            if need not in got:
                fail("%s does not receive the kek drop-in" % need)
        if miss:
            fail("workloads that read barbican.conf without the kek drop-in: %s" % sorted(miss))
        for d in docs:
            if d.get("kind") in ("Secret", "ConfigMap") and re.search(r"^kek\s*=", text(d), re.M):
                fail("%s %s carries a kek" % (d["kind"], d["metadata"]["name"]))

        own = {"barbican": {"simple_crypto_plugin": {"kek": "Literal7f3cKeyValueForTheGate0123456789abcd="}}}
        refused("a kek in values beside the generated one", {**ref, "conf": own}, "simple_crypto_own_kek", "Literal7f3c")

        def switch(**plugin):
            return {**ref, "conf": {"simple_crypto_own_kek": True, "barbican": {"simple_crypto_plugin": plugin}}}
        refused("the own-key switch without a kek", switch(), "is missing or empty")
        refused("the own-key switch with an empty kek", switch(kek=""), "is missing or empty")
        refused("the own-key switch with a list of no kek", switch(kek={"type": "multistring", "values": []}), "is missing or empty")
        refused("a multistring whose values are no list", switch(kek={"type": "multistring", "values": own["barbican"]["simple_crypto_plugin"]["kek"]}),
                "must be", "Literal7f3c")
        refused("a kek of the wrong length", switch(kek="Literal7f3cTooShort="), "exactly 32 bytes", "Literal7f3c")
        lit = render({**ref, "conf": {**own, "simple_crypto_own_kek": True}})
        if kek_es(lit):
            fail("a kek set in values and a generated one are both delivered")
        if not any("Literal7f3c" in text(d) for d in lit if d.get("kind") == "Secret"):
            fail("a kek set in values no longer reaches barbican.conf")
        other = render({**ref, "conf": {"barbican": {"crypto": {"enabled_crypto_plugins": ["p11_crypto"]}}}})
        if kek_es(other):
            fail("a kek is delivered with another crypto plugin")
        if kek_es(render({})):
            fail("a kek is delivered without a reference")
    for f in fails:
        print("FAIL: " + f)
    print("barbican kek: umbrella item, 9 renders, fernet proof; %d failure(s)" % len(fails))
    return 1 if fails else 0


sys.exit(main())
