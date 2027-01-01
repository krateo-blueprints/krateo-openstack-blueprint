#!/usr/bin/env python3
"""Every Secret, ConfigMap, claim and ServiceAccount a pod names must be one its chart renders.

    hack/validate-pod-references.py [repo-root] [component ...]

A pod spec that names an object nobody creates is valid YAML, renders without complaint and is
accepted by the API server. The pod then waits forever: `FailedMount ... configmap "x" not
found`, or a container that never starts because an env secret is missing. Nothing fails, so
nothing reports it.

The powerdns chart shipped exactly that (#179). Its own templates named the bin and etc
ConfigMaps after the Helm release (`<release>-powerdns-bin`), while the db-init job, rendered by
helm-toolkit, mounted the fixed names `powerdns-bin` and `powerdns-etc`. The two agree only when
the release is called `powerdns`, which is what the smoke test used. Krateo names a release after
the Composition plus a suffix (`powerdns-wvxf9xwb`), so on a real install the jobs waited on
FailedMount for as long as anyone watched.

So each chart is rendered under a release name unlike its chart name, the way Krateo names one,
and every reference a pod template makes is checked against the objects the same render
produced. A reference marked `optional: true` is skipped, because Kubernetes starts the pod
without it. Anything legitimately created outside the chart must be listed in ALLOWED below,
with the reason, so it is a reviewed decision and not a silent exception.

It fails when it measured nothing: a chart that does not render, or a run that found no pod
templates at all, is a failed measurement, not a pass.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("ERROR: PyYAML is required")

# The release name each chart is rendered under. Unlike the chart name, as Krateo's is: the
# Composition's name plus a generated suffix.
RELEASE_SUFFIX = "gate1234"

# Objects a pod may name although its own chart does not render them, as
# (component, kind, name): reason. Every entry is a decision someone reviewed. Adding one to make
# the gate pass without knowing who creates the object recreates the defect this gate exists for.
ALLOWED = {
    # Created at runtime by keystone's fernet-setup and credential-setup Jobs
    # (bin/_fernet-manage.py.tpl writes them through the API), then rotated by its CronJobs.
    ("keystone", "Secret", "keystone-fernet-keys"):
        "minted at runtime by keystone's fernet-setup Job",
    ("keystone", "Secret", "keystone-credential-keys"):
        "minted at runtime by keystone's credential-setup Job",
    # Minted once per install by powerdns's api-key-init Job (bin/_api-key-init.py.tpl), so the
    # key is in no rendered manifest. designate-worker reads the same Secret by name.
    ("powerdns", "Secret", "powerdns-api-key"):
        "minted at runtime by powerdns's api-key-init Job",
    ("designate", "Secret", "powerdns-api-key"):
        "minted at runtime by the powerdns component's api-key-init Job",
    # manila with an operator's own CephFS backend (krateo.shareBackend unmanaged, #426): upstream's manila-share mounts
    # the Ceph config and the manila client keyring, which on that path the operator provides, as for a standalone
    # cinder's unmanaged rbd1 wiring. The umbrella will project them from Ceph's own keys when CephFS lands (#308).
    ("manila", "ConfigMap", "ceph-etc"):
        "provided by the operator of an unmanaged CephFS share backend (#426); projected by the umbrella with #308",
    ("manila", "Secret", "manila-keyring"):
        "provided by the operator of an unmanaged CephFS share backend (#426); projected by the umbrella with #308",
}

# Real defects, each with an open issue. Listed on every run as KNOWN, so they stay visible, and
# not failed on, so the gate can guard every other chart meanwhile. An entry is removed by fixing
# the chart; until then the issue says why the object is still dangling.
KNOWN_DEFECTS = {}

# A chart whose spec from the umbrella depends on storage.backend (cinder; libvirt, nova and glance with a ceph backend,
# #196 and #308) is not rendered at its chart default -- cinder's (krateo.storageBackend: unmanaged) is upstream's rbd1
# wiring, which names the ConfigMap ceph-etc and the Secrets pvc-ceph-client-key and cinder-volume-rbd-keyring that only a
# standalone install's operator provides. It is rendered with exactly what the umbrella hands it (hack/umbrella_spec.py,
# the umbrella's own spec-building lines), once per storage.backend its schema accepts, and checked like every other
# chart; an ExternalSecret's target counts as a rendered Secret, since External Secrets Operator creates it. The one
# designed refusal: with none, cinder must refuse with its own message. Until #196 there was an allowlist here for those
# three objects; the refusal, and since #308 the projections, replaced it.
REFUSALS = {
    "none": "storage.backend is none (#196)",
}
# A chart that requires shared-filesystem (manila, #426) refuses as the umbrella delivers it: the umbrella provides no
# share backend yet, so profile full delivers it none. That refusal is designed and is asserted (it must refuse, with its
# own message); its templates are checked at the gate's chart render instead, which hack/gate_values.py gives the
# documented operator backend (hack/share-backend-operator-example.yaml).
SHARE_REFUSAL = "manila needs a share backend, and none is configured (#426)"


def umbrella(root: Path):
    return yaml.safe_load((root / "blueprints" / "openstack" / "chart" / "values.yaml").read_text()) or {}


def block_storage_components(root: Path):
    """Components the umbrella lists as requiring block-storage."""
    return {c["name"] for c in umbrella(root).get("components") or [] if "block-storage" in (c.get("requires") or [])}


def load_gate_values(root: Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("gate_values", str(root / "hack" / "gate_values.py"))
    gv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gv)
    return gv


def merged(base, extra):
    """`extra` laid over `base`, recursively over mappings."""
    out = dict(base or {})
    for k, v in (extra or {}).items():
        out[k] = merged(out.get(k), v) if isinstance(v, dict) and isinstance(out.get(k), (dict, type(None))) else v
    return out


def share_values(root: Path, component: str):
    """The operator share-backend values hack/gate_values.py renders a shared-filesystem chart with."""
    v = load_gate_values(root).values_for(component, str(root))
    if not v:
        sys.exit(f"FAIL: hack/gate_values.py gives {component} no values, so its refusal would be all this gate sees")
    return v


def shared_filesystem_components(root: Path):
    """Components the umbrella lists as requiring shared-filesystem."""
    return {c["name"] for c in umbrella(root).get("components") or [] if "shared-filesystem" in (c.get("requires") or [])}


def load_render_identity(root: Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("render_identity", root / "hack" / "render_identity.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_umbrella_spec(root: Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("umbrella_spec", root / "hack" / "umbrella_spec.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def backend_values(us, backend):
    """The umbrella values for one storage.backend: ceph-rook with glance's rbd store too, so every Ceph consumer is
    rendered managed once; ceph-external with the source Secrets it requires."""
    if backend == "none":
        return {}
    if backend == "ceph-rook":
        return {"storage": {"backend": backend, "ceph": {"glanceStore": "rbd"}}}
    if backend == "ceph-external":
        return {"storage": us.ceph_external_values()}
    sys.exit(f"FAIL: storage.backend {backend!r} is in the umbrella schema and this gate does not know how to render it")


def storage_backends(root: Path):
    import json
    schema = json.loads((root / "blueprints" / "openstack" / "chart" / "values.schema.json").read_text())
    return (((schema.get("properties") or {}).get("storage") or {}).get("properties") or {}).get("backend", {}).get("enum") or []

KINDS = ("Secret", "ConfigMap", "PersistentVolumeClaim", "ServiceAccount")

# The planted case of the completeness check (hack/gates.d/validate-pod-references.yaml runs it): with
# GATE_PLANT_DROP_DELIVERED=<component> the delivered renders of that component are skipped, as a future change to the
# modes could skip them, and the gate must fail naming it. A mutant, not a bypass: while it is set the gate exits non-zero
# whatever it found (see the end of main), so setting it by mistake fails CI instead of measuring less.
PLANT_DROP = os.environ.get("GATE_PLANT_DROP_DELIVERED", "")



def projection_problems(rendered, generated_roots):
    """#309 C: every ExternalSecret that reads a GENERATED root is refreshPolicy OnChange, with no refreshInterval: a root
    edited by hand (External Secrets Operator regenerates it, v2.14.0 externalsecret_controller.go:370) must reach no
    live credential until a rotation. Returns (checked, problems)."""
    checked, problems = 0, []
    for d in yaml.safe_load_all(rendered):
        if not isinstance(d, dict) or d.get("kind") != "ExternalSecret":
            continue
        spec = d.get("spec") or {}
        keys = {((x.get("remoteRef") or {}).get("key")) for x in spec.get("data") or []}
        if not keys & generated_roots:
            continue
        checked += 1
        if spec.get("refreshPolicy") != "OnChange" or "refreshInterval" in spec:
            problems.append("%s reads %s with refreshPolicy %r, refreshInterval %r: want OnChange and no interval"
                            % (d["metadata"]["name"], sorted(keys & generated_roots), spec.get("refreshPolicy"),
                               spec.get("refreshInterval")))
    return checked, problems


def stage_and_render(chart: Path, component: str, workdir: Path, values=None) -> str:
    staged = workdir / component
    if not staged.exists():
        shutil.copytree(chart, staged)
    cm = staged / "Chart.yaml"
    cm.write_text(cm.read_text().replace("CHART_VERSION", "0.0.0-gate"))
    toolkit = chart.parent.parent.parent / "charts" / "helm-toolkit"
    if (staged / "Chart.yaml").read_text().find("helm-toolkit") != -1 and toolkit.is_dir():
        (staged / "charts").mkdir(exist_ok=True)
        if not (staged / "charts" / "helm-toolkit").exists():
            shutil.copytree(toolkit, staged / "charts" / "helm-toolkit")
    release = f"{component}-{RELEASE_SUFFIX}"
    vf = workdir / f"{component}-values.yaml"
    if values:
        vf.write_text(yaml.safe_dump(values))
    r = subprocess.run(
        ["helm", "template", release, str(staged), "--namespace", "openstack"] + (["-f", str(vf)] if values else []),
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:1500])
    return r.stdout


def pod_templates(doc):
    """Yield (owner, podSpec) for every pod template a rendered object carries."""
    kind = doc.get("kind")
    name = (doc.get("metadata") or {}).get("name", "?")
    spec = doc.get("spec") or {}
    owner = f"{kind}/{name}"
    if kind == "Pod":
        yield owner, spec
    elif kind in ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"):
        yield owner, ((spec.get("template") or {}).get("spec") or {})
    elif kind == "CronJob":
        job = ((spec.get("jobTemplate") or {}).get("spec") or {})
        yield owner, ((job.get("template") or {}).get("spec") or {})


def references(pod):
    """Yield (kind, name, where) for every non-optional object a pod spec names."""
    for v in pod.get("volumes") or []:
        where = f"volume {v.get('name')}"
        s = v.get("secret")
        if s and not s.get("optional"):
            yield "Secret", s.get("secretName"), where
        c = v.get("configMap")
        if c and not c.get("optional"):
            yield "ConfigMap", c.get("name"), where
        p = v.get("persistentVolumeClaim")
        if p:
            yield "PersistentVolumeClaim", p.get("claimName"), where
        for src in (v.get("projected") or {}).get("sources") or []:
            ps, pc = src.get("secret"), src.get("configMap")
            if ps and not ps.get("optional"):
                yield "Secret", ps.get("name"), where + " (projected)"
            if pc and not pc.get("optional"):
                yield "ConfigMap", pc.get("name"), where + " (projected)"
    for c in (pod.get("containers") or []) + (pod.get("initContainers") or []):
        cname = c.get("name")
        for ef in c.get("envFrom") or []:
            sr, cr = ef.get("secretRef"), ef.get("configMapRef")
            if sr and not sr.get("optional"):
                yield "Secret", sr.get("name"), f"container {cname} envFrom"
            if cr and not cr.get("optional"):
                yield "ConfigMap", cr.get("name"), f"container {cname} envFrom"
        for e in c.get("env") or []:
            vf = e.get("valueFrom") or {}
            sk, ck = vf.get("secretKeyRef"), vf.get("configMapKeyRef")
            if sk and not sk.get("optional"):
                yield "Secret", sk.get("name"), f"container {cname} env {e.get('name')}"
            if ck and not ck.get("optional"):
                yield "ConfigMap", ck.get("name"), f"container {cname} env {e.get('name')}"
    sa = pod.get("serviceAccountName")
    if sa and sa != "default":
        yield "ServiceAccount", sa, "serviceAccountName"
    for ips in pod.get("imagePullSecrets") or []:
        yield "Secret", ips.get("name"), "imagePullSecrets"


def self_inconsistent(pod, claim_templates=()):
    """Yield (what, where) for faults inside one pod spec that the API server or the container runtime refuses.

    Both shipped (#179): aodh's alarms-cleaner CronJob mounted `aodh-etc-snippets` while its
    volume was spelled `aodh-et-etc-snippets`, so the CronJob was refused and the release
    failed; ceilometer's db-sync Job had no image, because values carried no
    images.tags.ceilometer_db_sync, so the Job was never created and every ceilometer pod waited
    on it. A render passes both, and the server only refuses them at apply time.

    And a mount inside a mounted Secret, ConfigMap or projected volume: such a volume is read-only, so the runtime cannot
    make the mount point and the container never starts ("read-only file system"). It happens when upstream starts to
    project a configuration folder into which this blueprint mounted its generated files one by one.
    """
    # A StatefulSet's volumeClaimTemplates are volumes too, though the pod spec does not list them.
    volumes = {v.get("name") for v in pod.get("volumes") or []} | set(claim_templates)
    for c in (pod.get("containers") or []) + (pod.get("initContainers") or []):
        cname = c.get("name")
        if not c.get("image"):
            yield "(no image)", f"container {cname} has no image"
        for m in c.get("volumeMounts") or []:
            if m.get("name") not in volumes:
                yield m.get("name"), f"container {cname} mounts volume {m.get('name')!r}, which the pod does not declare"
            inside = nested_in_read_only(pod, c, m)
            if inside:
                yield m.get("name"), (f"container {cname} mounts {m.get('mountPath')} inside {inside}, a read-only volume without "
                                      "that file: the container cannot start")


def nested_in_read_only(pod, container, mount):
    """The folder another mount of `container` puts a read-only volume on, with `mount` inside it and no such file there."""
    for v in pod.get("volumes") or []:
        sources = [v[k] for k in ("secret", "configMap") if v.get(k)]
        for s in (v.get("projected") or {}).get("sources") or []:
            sources += [x for x in s.values() if isinstance(x, dict)]
        if not sources:
            continue
        files = {i.get("path") for s in sources for i in s.get("items") or []}
        for o in container.get("volumeMounts") or []:
            if o.get("name") != v.get("name") or o.get("subPath"):
                continue
            folder = o["mountPath"].rstrip("/") + "/"
            # The folder's own mount is not inside it, with or without a slash at the end.
            inside = mount.get("mountPath", "").rstrip("/")
            if inside.startswith(folder) and inside[len(folder):] not in files:
                return folder
    return None


def controls():
    """The two faults of self_inconsistent, planted; and their right forms, which must pass."""
    def pod(*mounts):
        return {"volumes": [{"name": "etc", "emptyDir": {}},
                            {"name": "conf-d", "projected": {"sources": [{"secret": {"name": "s", "items": [{"key": "k", "path": "a.conf"}]}}]}},
                            {"name": "db", "secret": {"secretName": "db"}}],
                "containers": [{"name": "c", "image": "i", "volumeMounts": [dict(zip(("name", "mountPath", "subPath"), m)) for m in mounts]}]}
    folder = ("conf-d", "/etc/x/x.conf.d")
    cases = [("a mount inside a projected folder", pod(folder, ("db", "/etc/x/x.conf.d/90-db.conf", "u")), 1),
             ("a volume nobody declares", pod(("lost", "/a")), 1),
             ("a folder inside an emptyDir", pod(("etc", "/etc/x"), folder), 0),
             ("a file over one the folder has", pod(folder, ("db", "/etc/x/x.conf.d/a.conf", "u")), 0),
             ("a folder with a longer name beside it", pod(folder, ("db", "/etc/x/x.conf.d.old/b", "u")), 0)]
    return ["control: %s: %d fault(s) found, want %d" % (what, len(list(self_inconsistent(p))), n)
            for what, p, n in cases if len(list(self_inconsistent(p))) != n]


# The umbrella's credential roots (credentials.items[].secret), which its own ExternalSecrets create in the namespace every
# component shares. A chart rendered with the umbrella's references may name one directly: a ks-user Job reads its user's
# root, so the password moves before its readers (#228, check 17).
UMBRELLA_ROOTS = set()


def check(component, rendered):
    docs = [d for d in yaml.safe_load_all(rendered) if isinstance(d, dict)]
    have = {(d.get("kind"), (d.get("metadata") or {}).get("name")) for d in docs}
    # External Secrets Operator creates each ExternalSecret's target Secret.
    have |= {("Secret", ((d.get("spec") or {}).get("target") or {}).get("name") or d["metadata"]["name"])
             for d in docs if d.get("kind") == "ExternalSecret"}
    pods, dangling, known = 0, [], []
    for d in docs:
        claims = [(t.get("metadata") or {}).get("name")
                  for t in (d.get("spec") or {}).get("volumeClaimTemplates") or []]
        for owner, pod in pod_templates(d):
            pods += 1
            for what, where in self_inconsistent(pod, claims):
                dangling.append((owner, "pod spec", what, where))
            for kind, name, where in references(pod):
                if not name:
                    dangling.append((owner, kind, "(empty name)", where))
                    continue
                if (kind, name) in have or (component, kind, name) in ALLOWED or (kind == "Secret" and name in UMBRELLA_ROOTS):
                    continue
                if (component, kind, name) in KNOWN_DEFECTS:
                    known.append(("KNOWN", owner, kind, name, where, KNOWN_DEFECTS[(component, kind, name)]))
                    continue
                dangling.append((owner, kind, name, where))
    return pods, dangling, known


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    only = set(sys.argv[2:])
    charts = sorted(p.parent for p in (root / "blueprints").glob("*/chart/Chart.yaml"))
    charts = [c for c in charts if c.parent.name != "openstack"]  # the umbrella renders no pods
    if only:
        charts = [c for c in charts if c.parent.name in only]
    if not charts:
        sys.exit("FAIL: no component charts found -- nothing was measured")
    block = block_storage_components(root)
    share = shared_filesystem_components(root)
    backends = storage_backends(root)
    if block and "none" not in backends:
        sys.exit(f"FAIL: the umbrella schema's storage.backend enum is {backends}, without none, so "
                 f"{sorted(block)} cannot be rendered the way the umbrella delivers them")
    UMBRELLA_ROOTS.update(i["secret"] for i in (umbrella(root).get("credentials") or {}).get("items") or [])
    us = load_umbrella_spec(root)
    try:
        delivered = {b: us.specs(str(root), backend_values(us, b)) for b in backends}
    except us.SpecError as e:
        sys.exit(f"FAIL: {e}")
    vary = {c for c in delivered[backends[0]]
            if len({json.dumps(delivered[b].get(c), sort_keys=True) for b in backends}) > 1}
    # The specs the umbrella delivers, per profile, to the components that profile selects (a spec is delivered only to
    # a selected component: ceilometer's for identity, which does not select it, has no notification vhosts and is
    # refused by design). Each distinct (component, spec) is rendered once, for render_identity.
    profiles = (((json.loads((root / "blueprints" / "openstack" / "chart" / "values.schema.json").read_text())
                  .get("properties") or {}).get("profile") or {}).get("enum") or [])
    if not profiles:
        sys.exit("FAIL: the umbrella schema lists no profile, so no delivered spec can be rendered")
    as_delivered = {}
    try:
        for prof in profiles:
            sp, sel = us.specs(str(root), {"profile": prof}), us.selected(str(root), {"profile": prof})
            for c in sorted(sel):
                key = (c, json.dumps(sp.get(c) or {}, sort_keys=True))
                as_delivered.setdefault(key, []).append(prof)
    except us.SpecError as e:
        sys.exit(f"FAIL: {e}")
    if block - vary:
        sys.exit(f"FAIL: {sorted(block - vary)} require block-storage and their spec does not depend on storage.backend")

    # render_identity (H2 run 2, #309): every render here also must not hold two resources of one identity, which
    # helm template accepts and helm install refuses. Besides the modes this gate checks references in, each chart is
    # rendered once more as the umbrella delivers it (its spec from compositions.yaml), checked for identity only.
    ri = load_render_identity(root)
    required = load_gate_values(root).required_values(str(root))
    ledger = ri.Ledger("validate-pod-references")
    generated_roots = {i["secret"] for i in (umbrella(root).get("credentials") or {}).get("items") or []
                       if i.get("source") != "provided"}
    proj_checked, proj_problems, proj_control = 0, [], False
    total_pods, failures, unrendered, not_refused = 0, [], [], []
    delivered_ok = set()
    delivered_refused = set()
    with tempfile.TemporaryDirectory() as td:
        for chart in charts:
            component = chart.parent.name
            if component in vary:
                modes = [(f"storage.backend {b}", b, delivered[b].get(component) or {}) for b in backends]
            elif component in share:
                # manila (#426) refuses at its chart default; its templates are checked with the documented operator
                # backend, the same values every other gate renders it with (hack/gate_values.py).
                modes = [("operator share backend", None, share_values(root, component))]
            else:
                modes = [("", None, required.get(component))]
            if component not in vary and component != PLANT_DROP:
                for (c, js), profs in sorted(as_delivered.items()):
                    if c == component:
                        # swift and ironic (#548) also need the one value only the operator knows.
                        modes.append(("as the umbrella delivers it, profile %s" % "/".join(profs), "umbrella",
                                      merged(json.loads(js), required.get(component))))
            for label, backend, values in modes:
                tag = f"{component} ({label})" if label else component
                try:
                    rendered = stage_and_render(chart, component, Path(td), values)
                except RuntimeError as e:
                    want = REFUSALS.get(backend) if component in block else None
                    if want and want in str(e):
                        print(f"REFUSED {tag}: renders nothing, as designed: {want!r}")
                        continue
                    if backend == "umbrella" and component in share and SHARE_REFUSAL in str(e):
                        print(f"REFUSED {tag}: renders nothing, as designed: {SHARE_REFUSAL!r}")
                        delivered_refused.add(component)
                        continue
                    unrendered.append((tag, str(e)))
                    continue
                ledger.control(rendered)
                before = len(ledger.failures)
                ledger.check(tag, rendered)
                if backend == "umbrella" and component in share:
                    not_refused.append((tag, SHARE_REFUSAL))
                if backend == "umbrella":
                    c_n, c_p = projection_problems(rendered, generated_roots)
                    proj_checked += c_n
                    proj_problems += ["%s: %s" % (tag, x) for x in c_p]
                    if c_n and not proj_control:
                        # Planted: the first projection seen, with an hourly refresh, must be flagged.
                        es = next(d for d in yaml.safe_load_all(rendered) if isinstance(d, dict)
                                  and d.get("kind") == "ExternalSecret" and {((x.get("remoteRef") or {}).get("key"))
                                  for x in (d.get("spec") or {}).get("data") or []} & generated_roots)
                        es = json.loads(json.dumps(es)); es["spec"].pop("refreshPolicy", None)
                        es["spec"]["refreshInterval"] = "1h"
                        if not projection_problems(yaml.safe_dump(es), generated_roots)[1]:
                            proj_problems.append("control: a planted hourly projection was not flagged: this check "
                                                 "cannot say no")
                        proj_control = True
                    delivered_ok.add(component)
                    inner = len(failures)
                    for d in yaml.safe_load_all(rendered):
                        if isinstance(d, dict):
                            claims = [(t.get("metadata") or {}).get("name")
                                      for t in (d.get("spec") or {}).get("volumeClaimTemplates") or []]
                            for owner, pod in pod_templates(d):
                                failures += [(tag, owner, "pod spec", w, where) for w, where in self_inconsistent(pod, claims)]
                    print(f"{'OK  ' if len(ledger.failures) == before and len(failures) == inner else 'FAIL'} {tag}: identity and mounts")
                    continue
                if component in block and backend in REFUSALS:
                    not_refused.append((tag, REFUSALS[backend]))
                pods, dangling, known = check(component, rendered)
                total_pods += pods
                status = "OK  " if not dangling else "FAIL"
                print(f"{status} {tag}: {pods} pod templates, {len(dangling)} dangling")
                for lbl, owner, kind, name, where, issue in known:
                    print(f"{lbl} {tag}: {owner} {where} names {kind} {name!r} ({issue})")
                for owner, kind, name, where in dangling:
                    failures.append((tag, owner, kind, name, where))

    for component, err in unrendered:
        print(f"FAIL {component}: did not render, so nothing was measured: {err}")
    for tag, want in not_refused:
        print(f"FAIL {tag}: renders, and must refuse with {want!r}: with no backend its pods wait in Init forever")
    if total_pods == 0:
        print("FAIL: no pod templates rendered in any chart -- nothing was measured")
        return 1
    if failures:
        print(f"\nDANGLING REFERENCES: {len(failures)} (release named <component>-{RELEASE_SUFFIX})")
        for component, owner, kind, name, where in failures:
            print(f"  {component}: {owner} {where} names {kind} {name!r}, which the chart does not render")
        print("\nA pod naming an object nobody creates waits forever (FailedMount, or a container")
        print("that never starts) and nothing reports it. Render it from the chart, or, if another")
        print("component creates it, add it to ALLOWED in this script with the reason.")
    identity = ledger.report() + controls()
    identity += ["projection refresh: %s" % x for x in proj_problems]
    if not proj_checked or not proj_control:
        identity.append("projection refresh: %d projection(s) of generated roots checked, control ran: %s -- nothing "
                        "was measured" % (proj_checked, proj_control))
    # Every component some profile selects must have been rendered as the umbrella delivers it at least once (cinder
    # and any other storage-dependent chart is rendered per storage.backend instead): none may drop out unseen.
    want = {c for (c, _js) in as_delivered} - vary
    if only:
        want &= only

    def undelivered(rendered_ok):
        return sorted(want - rendered_ok)

    missing = undelivered(delivered_ok | delivered_refused)
    if missing:
        identity.append("no successful render as the umbrella delivers it for %s" % missing)
    if not want:
        identity.append("completeness: no profile selects any component, so nothing was checked")
    if PLANT_DROP:
        # A mutant, never a bypass: with the plant set this run measured less than the gate requires, so it cannot pass
        # whatever it found. The planted run in hack/gates.d/validate-pod-references.yaml requires the failure above
        # naming the dropped component, not merely a failure.
        identity.append("PLANTED MODE (GATE_PLANT_DROP_DELIVERED=%s): this run skipped that component's delivered "
                        "renders and can never pass; unset the variable for a real run" % PLANT_DROP)
    for f in identity:
        print(f"FAIL {f}")
    if failures or unrendered or not_refused or identity:
        return 1
    print(f"\nOK: {len(charts)} charts, {total_pods} pod templates, every reference rendered; identity: {ledger.summary()}; "
          f"{proj_checked} projection(s) of generated roots refresh OnChange (control refused)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
