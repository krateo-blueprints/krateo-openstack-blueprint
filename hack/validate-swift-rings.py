#!/usr/bin/env python3
"""Swift's rings reach every proxy, name the storage node, and survive when the builder Job runs again.

    hack/validate-swift-rings.py [repo-root]

Upstream's proxies read the rings from /etc/swift of their own node, where only the storage node and the builder's node have
them, and its builder Job writes the address of whatever node it runs on into the ring. Both work on a cluster with one node
only. Checked:

  1. rendered with the shared volume: the proxy takes all three rings from the claim, the builder Job runs where the storage
     pods run, and both the Job and the storage pods compare the ring with their own node's address;
  2. rendered without it (manifests.pvc false): the proxy runs on the storage node, the only one with the rings;
  3. the RENDERED ring-builder.sh and ring-copy.sh run against directories that stand in for nodes and the volume: a second
     run changes nothing, a new device joins the ring in place, a Job or a storage pod on another node is refused and changes
     nothing, a lost copy comes back from the other one, and a Job stopped half-way is followed by one that succeeds.
     Planted: with the comparison of the addresses taken out, the Job on another node must pass, or check 3 proves nothing.

swift-ring-builder is a stand-in here. SWIFT_RING_BUILDER=<program> runs the same cases with the real one.
Fails when helm or PyYAML is missing.
"""
import hashlib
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
RINGS = ("account", "container", "object")
FILES = [r + e for r in RINGS for e in (".builder", ".ring.gz")]
A, B = "192.0.2.11", "192.0.2.12"
fails = []

# The commands the scripts use, with the real program's table and exit codes: 1 is a warning, 2 an error.
STUB = r'''#!/usr/bin/env python3
import json, os, sys
path, command, rest = sys.argv[1], (sys.argv[2:3] or ["show"])[0], sys.argv[3:]
if command == "create":
    json.dump({"parts": 2 ** int(rest[0]), "replicas": float(rest[1]), "hours": rest[2], "devs": [], "table": []}, open(path, "w")); sys.exit(0)
try: ring = json.load(open(path))
except (OSError, ValueError): print("Problem occurred while reading builder file"); sys.exit(2)
if command == "add":
    o = dict(zip(rest[::2], rest[1::2]))
    ring["devs"].append([o["--ip"], o["--port"], o["--device"], float(o["--weight"])])
elif command == "rebalance":
    if not ring["devs"] or ring["replicas"] > len(ring["devs"]): print("Replica count requires more devices"); sys.exit(2)
    table = [i % len(ring["devs"]) for i in range(8)]
    if table == ring["table"]: print("No partitions could be reassigned."); sys.exit(1)
    ring["table"] = table
elif command == "write_ring":
    json.dump(ring, open(path[:-len(".builder")] + ".ring.gz", "w")); sys.exit(0)
elif command == "show":
    print("%s, build version 1\n%d partitions\nThe minimum number of hours is %s" % (path, ring["parts"], ring["hours"]))
    if ring["devs"]:
        print("Devices:   id region zone ip address:port replication ip:port  name weight partitions balance flags meta")
        for i, (ip, port, name, weight) in enumerate(ring["devs"]):
            print("%13d %6d %4d %s:%s %s:%s %5s %6.2f %10d %7.2f" % (i, 1, 1, ip, port, ip, port, name, weight, 4, 0))
    sys.exit(0)
else: print("unknown command " + command); sys.exit(2)
json.dump(ring, open(path, "w"))
'''


def fail(m):
    fails.append(m)


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp).resolve()
        chart = tmp / "swift"
        shutil.copytree(ROOT / "blueprints" / "swift" / "chart", chart, ignore=shutil.ignore_patterns("charts"))
        cy = chart / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-gate"))
        shutil.copytree(ROOT / "charts" / "helm-toolkit", chart / "charts" / "helm-toolkit")

        def render(pvc, devices=("d1",), replicas=1):
            values = {"labels": {"storage": {"node_selector_key": "the-storage-node", "node_selector_value": "yes"}},
                      "manifests": {"pvc": pvc},
                      "ring": {"replicas": replicas, "devices": [{"name": d, "weight": 100} for d in devices],
                               "shared_storage": {"name": "the-rings", "storageClassName": "example-rwx"}},
                      "conf": {"swift": {"swift_hash_path_prefix": "gateprefix", "swift_hash_path_suffix": "gatesuffix"}}}
            (tmp / "v.yaml").write_text(yaml.safe_dump(values))
            r = subprocess.run(["helm", "template", "swift", str(chart), "-n", "openstack", "-f", str(tmp / "v.yaml")],
                               capture_output=True, text=True)
            if r.returncode:
                raise SystemExit("FAILED MEASUREMENT: swift does not render: %s" % r.stderr.strip()[-300:])
            return {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(r.stdout) if d}

        # ---- 1 and 2: where the pods run and what they mount
        storage_node = {"the-storage-node": "yes"}
        for pvc in (True, False):
            docs = render(pvc)
            what = "manifests.pvc %s: " % str(pvc).lower()
            pods = {n: docs[k, n]["spec"]["template"]["spec"] for k, n in (("Deployment", "swift-proxy"), ("DaemonSet", "swift-storage"),
                                                                             ("Job", "swift-ring-builder"))}
            for n in ("swift-storage", "swift-ring-builder") + (() if pvc else ("swift-proxy",)):
                if pods[n].get("nodeSelector") != storage_node:
                    fail(what + "%s runs on %s, not on the storage node" % (n, pods[n].get("nodeSelector")))
            if pvc and pods["swift-proxy"].get("nodeSelector") == storage_node:
                fail(what + "the proxies are held on the storage node, although every node can read the rings")
            volumes = {v["name"]: v for v in pods["swift-proxy"]["volumes"]}
            mounts = {m["mountPath"]: m for m in pods["swift-proxy"]["containers"][0]["volumeMounts"]}
            for r in RINGS:
                v = volumes.get((mounts.get("/etc/swift/%s.ring.gz" % r) or {}).get("name")) or {}
                got = (v.get("persistentVolumeClaim") or {}).get("claimName") if pvc else (v.get("hostPath") or {}).get("path")
                if got != ("the-rings" if pvc else "/etc/swift"):
                    fail(what + "the proxy's %s ring comes from %s" % (r, {k: x for k, x in v.items() if k != "name"}))
            for n, c in (("swift-storage", "ring-copy"), ("swift-ring-builder", "ring-builder")):
                found = [x for x in (pods[n].get("initContainers") or []) + pods[n]["containers"] if x["name"] == c]
                env = {e["name"]: (((e.get("valueFrom") or {}).get("fieldRef")) or {}).get("fieldPath") for x in found for e in x.get("env") or []}
                if env.get("SWIFT_STORAGE_IP") != "status.hostIP":
                    fail(what + "%s/%s does not get its node's address" % (n, c))

        # ---- 3: the scripts
        work = tmp / "work"
        bin_ = tmp / "bin"
        bin_.mkdir()
        tool = bin_ / "swift-ring-builder"
        real = os.environ.get("SWIFT_RING_BUILDER")
        tool.write_text('#!/bin/sh\nexec %s "$@"\n' % real if real else STUB)
        tool.chmod(0o755)
        mv = bin_ / "mv"
        mv.write_text('#!/bin/sh\necho x >> %s\n[ $(wc -l < %s) != "$STOP" ] || { kill -9 $PPID; exit 1; }\nexec %s "$@"\n'
                      % (tmp / "steps", tmp / "steps", shutil.which("mv")))
        mv.chmod(0o755)
        scripts = {}

        def script(name, pvc=True, devices=("d1",), replicas=1):
            key = (pvc, devices, replicas)
            if key not in scripts:
                scripts[key] = render(*key)["ConfigMap", "swift-bin"]["data"]
            return scripts[key][name]

        def run(text, node, ip, stop=0):
            d = work / node
            d.mkdir(parents=True, exist_ok=True)
            (work / "shared").mkdir(exist_ok=True)
            (tmp / "steps").write_text("")
            for old, new in (("/etc/swift-rings", work / "shared"), ("/etc/swift", d), ("/dev/termination-log", work / "message"),
                             ("/tmp/termination-log", work / "message"), ("/tmp/rings", work / "rings")):
                text = text.replace(old, str(new))
            r = subprocess.run(["bash", "-c", text], capture_output=True, text=True,
                               env={"PATH": "%s:%s" % (bin_, os.environ["PATH"]), "SWIFT_STORAGE_IP": ip, "STOP": str(stop)})
            return r.returncode, r.stdout + r.stderr

        def state(*dirs):
            """Content and inode of every ring file. The inode counts: containers mount a ring as a single file."""
            out = {}
            for d in dirs:
                for f in FILES:
                    p = work / d / f
                    out[d, f] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_ino if f.endswith(".gz") else 0) if p.is_file() else None
            return out

        def devices(d, ring="object"):
            out = subprocess.run([str(tool), str(work / d / (ring + ".builder"))], capture_output=True, text=True).stdout
            return [(x.split()[3].rsplit(":", 1)[0], x.split()[5]) for x in out.split("Devices:")[-1].splitlines()[1:] if len(x.split()) > 6]

        def new():
            shutil.rmtree(work, ignore_errors=True)
            rc, out = run(script("ring-builder.sh"), "a", A)
            if rc or None in state("a", "shared").values() or [devices("a", r) for r in RINGS] != [[(A, "d1")]] * 3:
                fail("a new ring: exit %d, devices %s: %s" % (rc, [devices("a", r) for r in RINGS], out[-400:]))
                return False
            return True

        def refused(what, text, node, ip, word, *dirs):
            before = state(*dirs)
            rc, out = run(text, node, ip)
            if rc == 0 or word not in out or state(*dirs) != before:
                fail("%s: exit %d, %s, want a refusal and no change: %s" % (what, rc, "unchanged" if state(*dirs) == before else "CHANGED", out[-400:]))

        if not new():
            return 1
        if any(state("a")["a", f][0] != state("shared")["shared", f][0] for f in FILES):
            fail("the volume and the storage node hold different rings")
        first = state("a", "shared")
        rc, out = run(script("ring-builder.sh"), "a", A)
        if rc or state("a", "shared") != first:
            fail("the same Job again: exit %d, rings %s: %s" % (rc, "unchanged" if state("a", "shared") == first else "CHANGED", out[-400:]))
        rc, out = run(script("ring-copy.sh"), "a", A)
        if rc or state("a", "shared") != first:
            fail("the storage pod on the storage node: exit %d: %s" % (rc, out[-400:]))

        builder = script("ring-builder.sh")
        refused("the Job on another node", builder, "b", B, "names the storage node " + A, "a", "b", "shared")
        refused("a storage pod on another node", script("ring-copy.sh"), "b", B, "names the storage node " + A, "a", "b", "shared")
        refused("a storage pod on another node, no shared volume", script("ring-copy.sh", pvc=False), "b", B, "there is no account ring", "a", "b")

        # in place: the files of the first run now hold both devices
        rc, out = run(script("ring-builder.sh", devices=("d1", "d2")), "a", A)
        now = state("a", "shared")
        if rc or devices("shared") != [(A, "d1"), (A, "d2")]:
            fail("a second device: exit %d, devices %s: %s" % (rc, devices("shared"), out[-400:]))
        for key in first:
            if key[1].endswith(".gz") and (now[key][1] != first[key][1] or now[key][0] == first[key][0]):
                fail("a second device: %s/%s %s" % (key[0], key[1], "is another file now, running containers keep the old one" if now[key][1] != first[key][1] else "did not change"))
        rc, out = run(builder, "a", A)
        if rc or devices("shared") != [(A, "d1"), (A, "d2")]:
            fail("a device taken out of the values: exit %d, devices %s, want it to stay" % (rc, devices("shared")))

        for lost in ("a", "shared"):
            new()
            before = {f: v[0] for (_, f), v in state("a").items()}
            shutil.rmtree(work / lost)
            rc, out = run(builder, "a", A)
            if rc or {f: (v or [0])[0] for (_, f), v in state(lost).items()} != before:
                fail("the rings in %s are lost: exit %d, they did not come back the same: %s" % (lost, rc, out[-400:]))
        new()
        (work / "shared" / "object.ring.gz").unlink()
        (work / "shared" / "object.ring.gz").mkdir()
        rc, out = run(builder, "a", A)
        if rc or None in state("shared").values():
            fail("a directory in place of a ring: exit %d: %s" % (rc, out[-400:]))

        shutil.rmtree(work)
        refused("a new ring with more replicas than devices", script("ring-builder.sh", replicas=3), "a", A, "must not be higher", "a", "shared")

        steps = 0
        for stop in range(1, 20):
            shutil.rmtree(work, ignore_errors=True)
            if run(builder, "a", A, stop)[0] == 0:
                break
            steps = stop
            rc, out = run(builder, "a", A)
            if rc or None in state("a", "shared").values() or devices("a") != [(A, "d1")]:
                fail("the Job after one that was stopped at step %d: exit %d: %s" % (stop, rc, out[-400:]))
        if steps != 6:
            fail("writing the builder files was stopped at %d steps, want 6" % steps)

        new()
        planted = builder.replace("$1 != ip {print $1}", "0 {print $1}")
        if planted == builder or run(planted, "b", B)[0] != 0:
            fail("control: without the comparison the Job on another node still fails, so this check cannot tell")
    return 1 if fails else 0


code = main()
for f in fails:
    print("FAIL: " + f)
if code == 0:
    print("OK: every proxy gets swift's rings, they name the storage node, and the builder Job can run again")
sys.exit(code)
