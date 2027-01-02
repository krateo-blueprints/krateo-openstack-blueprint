#!/usr/bin/env python3
"""swift's hash path prefix and suffix are secrets of one installation, and a device written with others is refused.

    hack/validate-swift-hash-path.py [repo-root]

Swift mixes both into the hash that decides where every object is stored. Upstream publishes a placeholder for each and renders
it into a ConfigMap; and once something is stored, another value makes everything stored before answer 404. Checked:

  1. the umbrella generates both, as plain Password roots that swift alone lists, and `rotate` does not accept them;
  2. rendered with the references the umbrella passes, swift.conf comes from an ExternalSecret that reads both roots, every
     container that mounts swift.conf takes it from that Secret, and no ConfigMap holds either line;
  3. swift refuses to render without them, and with upstream's placeholder; a value set by the install wins over its reference;
  4. the RENDERED storage-init.sh runs against two directories that stand in for devices: new ones get a fingerprint and the same
     values pass again, also when swift.conf is laid out otherwise; other values, data without a fingerprint, a missing device, an
     unreadable one and a swift.conf without the values are refused, and then NO device is marked, not even an empty one; a
     replaced device is marked again beside one that holds data; values that were wrong can be corrected; and a pod stopped
     between any two steps of the marking is followed by one that succeeds.
     Planted: with the comparison taken out, the run with other values must pass, or check 4 proves nothing.

Fails when helm or PyYAML is missing.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
UMB = ROOT / "blueprints" / "openstack" / "chart"
PARTS = ("prefix", "suffix")
fails = []


def fail(m):
    fails.append(m)


def merged(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = merged(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def run_init(script, node, conf, stop=0):
    """Run the rendered storage-init.sh with its paths moved into a temporary directory and its account commands stubbed. `stop`:
    the script is killed in place of its n-th call of sync or mv, which are the steps of the marking."""
    work = node.parent
    stubs = work / "stubs"
    stubs.mkdir(exist_ok=True)
    for name in ("getent", "groupadd", "useradd", "chown", "chmod"):
        (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        os.chmod(stubs / name, 0o755)
    (work / "steps").write_text("")
    for name in ("sync", "mv"):
        (stubs / name).write_text("#!/bin/sh\necho x >> %s\n[ $(wc -l < %s) != %d ] || { kill -9 $PPID; exit 1; }\nexec %s \"$@\"\n"
                                  % (work / "steps", work / "steps", stop, shutil.which(name)))
        os.chmod(stubs / name, 0o755)
    (work / "swift.conf").write_text(conf)
    text = script.replace("/var/", str(work / "var") + "/")
    text = text.replace("/etc/swift/swift.conf", str(work / "swift.conf")).replace("/srv/node", str(node))
    r = subprocess.run(["bash", "-c", text], capture_output=True, text=True,
                       env={"PATH": "%s:%s" % (stubs, os.environ["PATH"])})
    return r.returncode, r.stdout + r.stderr


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    uv = yaml.safe_load((UMB / "values.yaml").read_text())
    items = {i["id"]: i for i in uv["credentials"]["items"]}
    rotate = (UMB / "values.schema.json").read_text()
    refs = {}
    for part in PARTS:
        cid = "swift-hash-path-" + part
        item = items.get(cid)
        if not item or any(item.get(k) for k in ("generator", "source", "retired")):
            fail("the umbrella has no generated Password item %s" % cid)
            continue
        if item["path"] != "endpoints.object_store.auth.hash_path_%sFrom" % part:
            fail("%s is passed at %s, which the chart does not read" % (cid, item["path"]))
        users = [c["name"] for c in uv["components"] if cid in (c.get("credentials") or [])]
        if users != ["swift"]:
            fail("%s is listed by %s, want swift alone" % (cid, users))
        if '"%s"' % cid in rotate:
            fail("the umbrella's schema names %s: it must not be possible to rotate it" % cid)
        refs["hash_path_%sFrom" % part] = {"store": uv["credentials"]["store"], "secret": item["secret"], "key": item["key"]}
    if fails:
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        chart = tmp / "swift"
        shutil.copytree(ROOT / "blueprints" / "swift" / "chart", chart, ignore=shutil.ignore_patterns("charts"))
        cy = chart / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
        shutil.copytree(ROOT / "charts" / "helm-toolkit", chart / "charts" / "helm-toolkit")
        base = {"ring": {"devices": [{"name": "d1", "weight": 100}, {"name": "d2", "weight": 100}], "shared_storage": {"storageClassName": "example-rwx"}}}
        by_ref = merged(base, {"endpoints": {"object_store": {"auth": refs}}})

        def render(values):
            (tmp / "v.yaml").write_text(yaml.safe_dump(values))
            r = subprocess.run(["helm", "template", "swift", str(chart), "-n", "openstack", "-f", str(tmp / "v.yaml")],
                               capture_output=True, text=True)
            return ([d for d in yaml.safe_load_all(r.stdout) if d] if r.returncode == 0 else None), r.stderr

        def named(docs, kind, name):
            return [d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name]

        docs, err = render(by_ref)
        if docs is None:
            fail("swift does not render with the umbrella's references: %s" % err.strip()[-300:])
            return 1
        es = named(docs, "ExternalSecret", "swift-conf")
        body = es[0]["spec"]["target"]["template"]["data"]["swift.conf"] if es else ""
        read = {e["secretKey"]: e["remoteRef"]["key"] for e in es[0]["spec"]["data"]} if es else {}
        if read != {p: items["swift-hash-path-" + p]["secret"] for p in PARTS}:
            fail("swift-conf reads %s, not both roots" % read)
        for part in PARTS:
            if "swift_hash_path_%s = {{ .%s }}\n" % (part, part) not in body:
                fail("swift.conf does not take its %s from the root" % part)
        for d in docs:
            if d["kind"] == "ConfigMap" and any("swift_hash_path_%s =" % p in str(v) for v in (d.get("data") or {}).values() for p in PARTS):
                fail("ConfigMap %s holds a hash path line" % d["metadata"]["name"])
        mounts = 0
        for d in docs:
            spec = (((d.get("spec") or {}).get("template") or {}).get("spec") or {})
            secrets = {v["name"]: (v.get("secret") or {}).get("secretName") for v in spec.get("volumes") or []}
            for c in (spec.get("initContainers") or []) + (spec.get("containers") or []):
                for m in c.get("volumeMounts") or []:
                    if m["mountPath"] == "/etc/swift/swift.conf":
                        mounts += 1
                        if secrets.get(m["name"]) != "swift-conf":
                            fail("%s/%s mounts swift.conf from %s" % (d["metadata"]["name"], c["name"], m["name"]))
        if not mounts:
            fail("no container mounts swift.conf, so nothing was checked")

        def values(prefix, suffix, start=base):
            return merged(start, {"conf": {"swift": {"swift_hash_path_prefix": prefix, "swift_hash_path_suffix": suffix}}})
        for what, v, word in (("without them", base, "has no default"),
                              ("with the placeholder", values("CHANGE_ME_PREFIX", "CHANGE_ME_SUFFIX", by_ref), "published placeholder"),
                              ("with a template action as a value", values("{{x}}", "abc", by_ref), "published placeholder")):
            got, err = render(v)
            if got is not None or word not in err:
                fail("swift %s: %s" % (what, "renders" if got is not None else "fails for another reason: " + err.strip()[-200:]))
        got, err = render(values("gateprefix", "gatesuffix", by_ref))
        own = named(got or [], "Secret", "swift-conf")
        if named(got or [], "ExternalSecret", "swift-conf") or not own or "= gateprefix\n" not in own[0]["stringData"]["swift.conf"]:
            fail("a value set by the install does not win over its reference %s" % err.strip()[-200:])

        script = named(docs, "ConfigMap", "swift-bin")[0]["data"]["storage-init.sh"]
        node = tmp / "work" / "node"
        devs = [node / "d1", node / "d2"]
        one = body.replace("{{ .prefix }}", "aaa").replace("{{ .suffix }}", "bbb")
        two = body.replace("{{ .prefix }}", "ccc").replace("{{ .suffix }}", "bbb")

        def fresh(*which):
            for d in which or devs:
                shutil.rmtree(d, ignore_errors=True)
                d.mkdir(parents=True)

        def store(d, where="objects/0/abc"):
            (d / where).mkdir(parents=True)

        def marks():
            return [(d / ".hash-path-id").read_text().strip() if (d / ".hash-path-id").exists() else None for d in devs]

        def expect(what, conf, want, word="", text=script):
            """want: the marks afterwards when it must pass, or None when it must be refused and change no mark."""
            before = marks()
            rc, out = run_init(text, node, conf)
            if (rc == 0) != (want is not None) or word not in out or marks() != (before if want is None else want):
                fail("%s: exit %d, marks %s, want %s: %s" % (what, rc, marks(), want or "a refusal and no change", out[-300:]))

        fresh()
        run_init(script, node, one)
        good = marks()[0]
        fresh()
        run_init(script, node, two)
        other = marks()[0]
        if not good or not other or len(good) != 64 or good == other:
            fail("the fingerprints of two pairs of values are %s and %s" % (good, other))
            return 1

        fresh()
        expect("new devices", one, [good] * 2)
        for d in devs:
            store(d)
        expect("the same values again", one, [good] * 2)
        expect("the same values, written a=b and in another order", "[swift-hash]\nswift_hash_path_prefix=aaa\nswift_hash_path_suffix=bbb  \n", [good] * 2)
        expect("other values, both devices hold data", two, None, "another hash path")
        planted = script.replace('"$MARK" != "$HASH_ID"', '"$MARK" = "planted"')
        if planted == script or run_init(planted, node, two)[0] != 0:
            fail("control: without the comparison the run with other values still fails, so this check cannot tell")
        # the prefix and suffix swapped are other values, and so is the boundary between them
        expect("prefix and suffix swapped", "swift_hash_path_prefix = bbb\nswift_hash_path_suffix = aaa\n", None, "another hash path")
        fresh(devs[1])
        expect("one of two devices replaced", one, [good] * 2)
        for where in ("accounts/5", "containers/5", "objects-1/5", "async_pending/a", "quarantined/objects"):
            fresh(devs[0])
            store(devs[0], where)
            expect("%s without a fingerprint" % where, one, None, "holds Swift data")

        fresh(devs[1])
        fresh(devs[0])
        store(devs[0])
        (devs[0] / ".hash-path-id").write_text(good + "\n")
        expect("one of two devices replaced while the values are wrong", two, None, "another hash path")
        expect("then the values are corrected", one, [good] * 2)
        fresh()
        expect("wrong values on new devices", two, [other] * 2)
        (devs[0] / "objects").mkdir()
        (devs[0] / "objects" / "auditor_status_ALL.json").write_text("{}")
        expect("then corrected before anything was stored", one, [good] * 2)
        (devs[0] / ".hash-path-id").write_text("")
        (devs[1] / ".hash-path-id").unlink()
        expect("an empty fingerprint on a device without data", one, [good] * 2)

        fresh()
        for conf in ("", "swift_hash_path_prefix = aaa\n", "swift_hash_path_prefix = aaa\nswift_hash_path_suffix =\n"):
            expect("swift.conf %r" % conf, conf, None, "does not hold")
        shutil.rmtree(devs[1])
        expect("one of two devices is missing", one, None, "STORAGE VALIDATION FAILED")
        fresh()
        store(devs[0])
        expect("a device whose content cannot be read", one, None, "cannot be read", script.replace("$(find ", "$(false "))

        steps = 0
        for stop in range(1, 20):
            fresh()
            rc, out = run_init(script, node, one, stop)
            if rc == 0:
                break
            steps = stop
            if any(m not in (None, good) for m in marks()):
                fail("stopped at step %d: a half written fingerprint: %s" % (stop, marks()))
            expect("the pod after one that was stopped at step %d" % stop, one, [good] * 2)
        if steps != 6:
            fail("the marking of two devices was stopped at %d steps, want 6: three for each" % steps)
    return 1 if fails else 0


code = main()
for f in fails:
    print("FAIL: " + f)
if code == 0:
    print("OK: swift's hash path prefix and suffix are generated, secret, never rotated, and bound to each device")
sys.exit(code)
