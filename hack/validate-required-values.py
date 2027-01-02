#!/usr/bin/env python3
"""No component chart ships a default that belongs to one cluster: a StorageClass name, or a cluster's DNS address.

    hack/validate-required-values.py [repo-root] | --self-test

Upstream's defaults name classes (`general`, `nfs-provisioner`) that exist only where its own tooling created them, and
ironic's cleaning subnet used one cluster's DNS address. A claim for a class that does not exist stays Pending, and a
wrong DNS server fails only when a bare-metal node boots.
  1. every StorageClass name in every component chart's values.yaml is empty or `default` (the cluster's default class);
  2. swift and ironic refuse to render without their one required value, the refusal names the key, and
     hack/required-values-example.yaml is enough and reaches the object; ironic renders without it when its Job is off;
  3. the optional claims of cinder and mariadb name no class at `default`, and name the one they are given.
--self-test: rule 1 must reject the values this check was written for, and accept the neutral ones.
"""
import glob, os, shutil, subprocess, sys, tempfile
import yaml

SELF = "--self-test" in sys.argv
ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not SELF else ".")
sys.path.insert(0, os.path.join(ROOT, "hack"))
import gate_values  # noqa: E402

CLASS_KEYS = ("class_name", "storageClassName", "storageClass", "storage_class")
NEUTRAL = (None, "", "default")


def class_names(v, path=""):
    if isinstance(v, dict):
        for k, x in v.items():
            p = "%s.%s" % (path, k) if path else str(k)
            if k in CLASS_KEYS and not isinstance(x, (dict, list)):
                yield p, x
            else:
                yield from class_names(x, p)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from class_names(x, "%s[%d]" % (path, i))


def named(v):
    return ["%s: %s" % (p, x) for p, x in class_names(v) if x not in NEUTRAL]


if SELF:
    old = [{"volume": {"backup": {"class_name": "general"}}}, {"ring": {"shared_storage": {"storageClassName": "nfs-provisioner"}}},
           {"a": [{"storageClass": "fast"}]}]
    new = [{"volume": {"class_name": "default"}}, {"ring": {"shared_storage": {"storageClassName": ""}}}, {"storageClass": None}]
    if any(not named(v) for v in old) or any(named(v) for v in new):
        sys.exit("SELF-TEST FAILED: rule 1 does not tell a cluster's class from a neutral value")
    print("OK: rule 1 rejects %d named classes and accepts %d neutral values" % (len(old), len(new)))
    sys.exit(0)

problems = []
charts = sorted(glob.glob(os.path.join(ROOT, "blueprints", "*", "chart", "values.yaml")))
seen = 0
for p in charts:
    v = yaml.safe_load(open(p)) or {}
    seen += len(list(class_names(v)))
    problems += ["%s sets %s: no such class exists on every cluster" % (os.path.relpath(p, ROOT), n) for n in named(v)]
if not charts or not seen:
    sys.exit("FAILED MEASUREMENT: no StorageClass value found in %d chart(s)" % len(charts))

tmp = tempfile.mkdtemp()
try:
    def stage(name):
        c = os.path.join(tmp, name)
        shutil.copytree(os.path.join(ROOT, "blueprints", name, "chart"), c, ignore=shutil.ignore_patterns("charts"))
        body = open(os.path.join(c, "Chart.yaml")).read()   # read before opening for write: "w" truncates first
        open(os.path.join(c, "Chart.yaml"), "w").write(body.replace("CHART_VERSION", "0.0.0-gate"))
        shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(c, "charts", "helm-toolkit"))
        return c

    def render(chart, *args):
        r = subprocess.run(["helm", "template", os.path.basename(chart), chart, "-n", "openstack", "--kube-version", "1.36.0", *args],
                           capture_output=True, text=True)
        return ([d for d in yaml.safe_load_all(r.stdout) if d] if r.returncode == 0 else None), r.stderr

    def claim(docs, name):
        made = [d for d in docs or [] if d["kind"] == "PersistentVolumeClaim"]
        # mariadb's backup claim is not in the release (#640): a hook Job gets it as JSON and creates it.
        for d in docs or []:
            if d["kind"] == "Job":
                made += [yaml.safe_load(e["value"]) for c in d["spec"]["template"]["spec"]["containers"]
                         for e in c.get("env") or [] if e["name"] == "CLAIM" and e.get("value")]
        return next((d["spec"] for d in made if d["metadata"]["name"] == name), None)

    required = gate_values.required_values(ROOT)
    KEYS = {"swift": "ring.shared_storage.storageClassName", "ironic": "network.pxe.neutron_subnet_dns_nameserver"}
    if set(required) != set(KEYS):
        problems.append("%s names %s, and this check knows %s" % (gate_values.REQUIRED_VALUES, sorted(required), sorted(KEYS)))
    for name, key in KEYS.items():
        c = stage(name)
        docs, err = render(c)
        if docs is not None:
            problems.append("%s renders with no %s" % (name, key))
        elif key not in err or "has no default" not in err:
            problems.append("%s fails without %s, but not with the refusal that names it: %s" % (name, key, err.strip()[-200:]))
        docs, err = render(c, *gate_values.helm_args(c, ROOT))
        if docs is None:
            problems.append("%s does not render with its example value: %s" % (name, err.strip()[-200:]))
            continue
        want = required[name]
        for k in key.split("."):
            want = want[k]
        if want not in yaml.safe_dump_all(docs):
            problems.append("%s: the value of %s reaches no object" % (name, key))
        if name == "swift" and (claim(docs, "swift-shared-storage") or {}).get("storageClassName") != want:
            problems.append("swift-shared-storage does not carry the class it was given")
        if name == "ironic" and render(c, "--set", "manifests.job_manage_cleaning_network=false")[0] is None:
            problems.append("ironic needs %s even with the Job that uses it switched off" % key)

    CLAIMS = [
        ("cinder", "cinder-backup", "backup.posix.volume.class_name",
         ["--set", "manifests.pvc_backup=true", "--set", "conf.cinder.DEFAULT.backup_driver=cinder.backup.drivers.posix.PosixBackupDriver"]),
        ("cinder", "cinder-conversion", "conversion.volume.class_name",
         ["--set", "manifests.pvc_conversion=true", "--set", "conf.enable_conversion_pvc=true"]),
        ("mariadb", "mariadb-backup-data", "volume.backup.class_name",
         ["--set", "manifests.pvc_backup=true", "--set", "manifests.cron_job_mariadb_backup=true",
          "--set", "conf.backup.enabled=true"]),
    ]
    staged = {n: stage(n) for n in ("cinder", "mariadb")}
    for name, pvc, key, args in CLAIMS:
        args = gate_values.helm_args(staged[name], ROOT) + args
        for given, want in ((None, None), ("some-class", "some-class")):
            docs, err = render(staged[name], *args, *(["--set", "%s=%s" % (key, given)] if given else []))
            spec = claim(docs, pvc)
            if spec is None:
                problems.append("%s: no %s claim rendered, nothing measured: %s" % (name, pvc, err.strip()[-200:]))
            elif spec.get("storageClassName") != want or ("storageClassName" in spec) != bool(want):
                problems.append("%s: %s with %s=%s names class %r, want %r" % (name, pvc, key, given or "the default", spec.get("storageClassName"), want))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if problems:
    for p in problems:
        print("::error::" + p)
    sys.exit(1)
print("OK: %d StorageClass values in %d charts name no cluster's class; %s refuse to render without their required value; "
      "3 optional claims follow the cluster's default class or the one given" % (seen, len(charts), " and ".join(sorted(KEYS))))
