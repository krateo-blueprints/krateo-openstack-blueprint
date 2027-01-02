"""The values a gate renders a component chart with: what the umbrella delivers for its storage (#308) and its broker (#618).

    gate_values.helm_args(chart_dir) -> ["-f", <file>] or []

cinder's chart default refuses to render (krateo.storageBackend: none, #196): through the umbrella it always receives
storage.backend, and a standalone Cinder Composition must choose. So a gate that renders every chart at its defaults
would render cinder's refusal and measure nothing of it. Each such gate passes these arguments, placed BEFORE its own
values files so its own overrides still win.

For a chart whose umbrella entry requires block-storage (cinder), the values are exactly what storage.backend
ceph-external adds to the spec the umbrella delivers it, compared with none: krateo.storageBackend, the krateo.ceph
references to the copied keys, and the rbd1 pool, user and libvirt secret UUID. They are computed from the umbrella's own
spec-building lines (hack/umbrella_spec.py), never written here, so they cannot drift from what the umbrella does. One
render covers both Ceph backends: the chart receives the same values for ceph-rook, whose references name the same
copied roots.

For a chart whose umbrella entry requires shared-filesystem (manila, #426), the umbrella provides no backend yet, so
there is nothing it delivers to render with; the chart renders as the documented operator path does, from one file,
hack/share-backend-operator-example.yaml (krateo.shareBackend unmanaged, one CephFS-native backend). A chart that needs
none of these and names no broker gets no arguments, so its render is the command it always was.

swift and ironic each require one value that is a fact of the cluster and has no default. The umbrella delivers none, so
they render with the placeholders in hack/required-values-example.yaml.

Every chart that names the broker receives its address, endpoints.oslo_messaging.hosts.default: the service charts' own
default is the Service of the broker that ran before #618, which nothing renders any more, and the umbrella always
delivers haTopology.messagingService instead.

The component is the staged chart's Chart.yaml `name`, which equals its blueprint directory for every chart here, so a
gate need not thread the name through its staging. Raises GateValuesError when the umbrella cannot be rendered: a gate
must fail, never render cinder's refusal and call that a measurement.
"""
import atexit
import json
import os
import shutil
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class GateValuesError(Exception):
    pass


_cache = {}
_tmp = []


def _cleanup():
    for d in _tmp:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup)


def block_storage_components(root=ROOT):
    uv = yaml.safe_load(open(os.path.join(root, "blueprints", "openstack", "chart", "values.yaml"))) or {}
    return {c["name"] for c in uv.get("components") or [] if "block-storage" in (c.get("requires") or [])}


def delta(new, old):
    """The parts of `new` that differ from `old`, recursively over mappings."""
    out = {}
    for k, v in (new or {}).items():
        if isinstance(v, dict) and isinstance((old or {}).get(k), dict):
            d = delta(v, old[k])
            if d:
                out[k] = d
        elif (old or {}).get(k) != v:
            out[k] = v
    return out


def written_selectors(docs):
    """{Service name: selector} for a Service whose selector its chart leaves to a controller: mariadb-controller writes
    the whole selector of the Service MARIADB_MASTER_SERVICE_NAME, MARIADB_MASTER_SERVICE_SELECTOR plus the name of
    the primary's pod. Read from the rendered Deployment, so what the gates follow is what the controller is told. A gate that
    sees only the Service sees no pod behind it, and with that every wait on MariaDB."""
    out = {}
    for d in docs:
        if not isinstance(d, dict) or d.get("kind") != "Deployment":
            continue
        for c in d["spec"]["template"]["spec"].get("containers") or []:
            env = {e.get("name"): e.get("value") for e in c.get("env") or []}
            name, selector = env.get("MARIADB_MASTER_SERVICE_NAME"), env.get("MARIADB_MASTER_SERVICE_SELECTOR")
            if not name and not selector:
                continue
            selector = json.loads(selector or "null")
            if not name or not isinstance(selector, dict) or not selector:
                raise GateValuesError("Deployment %s: the master Service or its selector is not given" % d["metadata"]["name"])
            out[name] = selector
    return out


def shared_filesystem_components(root=ROOT):
    uv = yaml.safe_load(open(os.path.join(root, "blueprints", "openstack", "chart", "values.yaml"))) or {}
    return {c["name"] for c in uv.get("components") or [] if "shared-filesystem" in (c.get("requires") or [])}


SHARE_BACKEND_EXAMPLE = os.path.join("hack", "share-backend-operator-example.yaml")
REQUIRED_VALUES = os.path.join("hack", "required-values-example.yaml")


def required_values(root=ROOT):
    """{component: values} for the charts that refuse to render without a value no default can carry."""
    try:
        with open(os.path.join(root, REQUIRED_VALUES)) as f:
            v = yaml.safe_load(f)
    except OSError as e:
        raise GateValuesError("cannot read %s: %s" % (REQUIRED_VALUES, e))
    if not isinstance(v, dict) or not v:
        raise GateValuesError("%s names no component" % REQUIRED_VALUES)
    return v


def values_for(component, root=ROOT):
    key = (root, component)
    if key in _cache:
        return _cache[key]
    if component in shared_filesystem_components(root):
        # manila (#426): its chart refuses with no share backend chosen, and the umbrella provides none yet, so there is
        # nothing the umbrella delivers to render it with. It renders as the documented operator path does instead:
        # krateo.shareBackend unmanaged plus one backend, from one file (hack/share-backend-operator-example.yaml).
        p = os.path.join(root, SHARE_BACKEND_EXAMPLE)
        try:
            with open(p) as f:
                v = yaml.safe_load(f) or {}
        except OSError as e:
            raise GateValuesError("cannot read %s, the values %s renders with: %s" % (SHARE_BACKEND_EXAMPLE, component, e))
        if (v.get("krateo") or {}).get("shareBackend") != "unmanaged":
            raise GateValuesError("%s sets no krateo.shareBackend unmanaged: %s would render its refusal"
                                  % (SHARE_BACKEND_EXAMPLE, component))
        _cache[key] = v
        return v
    if component not in block_storage_components(root):
        _cache[key] = required_values(root).get(component) or {}
        return _cache[key]
    import importlib.util
    spec = importlib.util.spec_from_file_location("umbrella_spec", os.path.join(root, "hack", "umbrella_spec.py"))
    us = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(us)
    try:
        none = us.specs(root, {}).get(component)
        ext = us.specs(root, {"storage": us.ceph_external_values()}).get(component)
    except us.SpecError as e:
        raise GateValuesError("cannot compute what the umbrella delivers %s: %s" % (component, e))
    if none is None or ext is None:
        raise GateValuesError("the umbrella delivers no spec to %s" % component)
    d = delta(ext, none)
    if ((d.get("krateo") or {}).get("storageBackend")) != "ceph-external" or not (d.get("krateo") or {}).get("ceph"):
        raise GateValuesError("the umbrella's ceph-external delta for %s carries no storageBackend and references: %s"
                              % (component, d))
    _cache[key] = d
    return d


# What a workload that is off by default needs beside its own switch. mariadb's backup refuses to render without its scripts and
# its claim: without them no run could work.
WORKLOAD_NEEDS = {"mariadb": {"conf": {"backup": {"enabled": True}}, "volume": {"backup": {"enabled": True}},
                              "manifests": {"pvc_backup": True}}}


def every_workload(component, on):
    """The values that switch on every workload in `on` ({manifests switch: True})."""
    needs = WORKLOAD_NEEDS.get(component) or {}
    return dict(needs, manifests=dict(needs.get("manifests") or {}, **on))


def switch_args(switches):
    """helm's arguments that switch on each of `switches` ({manifests}), with the reference the rally test pod needs: without a
    password of its own a chart refuses that pod."""
    out = [x for k in switches for x in ("--set", "manifests.%s=true" % k)]
    if "pod_rally_test" in switches:
        for k, v in (("store", "gate"), ("secret", "gate-test-user"), ("key", "password")):
            out += ["--set", "endpoints.identity.auth.test.passwordFrom.%s=%s" % (k, v)]
    return out


def component_of(chart_dir):
    with open(os.path.join(str(chart_dir), "Chart.yaml")) as f:
        return (yaml.safe_load(f) or {}).get("name") or os.path.basename(os.path.dirname(os.path.abspath(str(chart_dir))))


def messaging_address(component, root=ROOT):
    """{"endpoints": {"oslo_messaging": {"hosts": {"default": <the broker's Service>}}}} for a chart the umbrella hands it to."""
    uv = yaml.safe_load(open(os.path.join(root, "blueprints", "openstack", "chart", "values.yaml"))) or {}
    topo = uv.get("haTopology") or {}
    svc = topo.get("messagingService")
    if not svc:
        raise GateValuesError("the umbrella's haTopology.messagingService is empty: the broker's address is unknown")
    if not any(component in (topo.get(k) or []) for k in ("messaging", "messagingByService", "messagingScrape")):
        return {}
    return {"endpoints": {"oslo_messaging": {"hosts": {"default": svc}}}}


def overlay(base, over):
    """`over` laid over `base`, recursively over mappings; neither is changed."""
    out = dict(base or {})
    for k, v in (over or {}).items():
        out[k] = overlay(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


# Switches a chart refuses with its own image, because the program is not in it (hack/oslo-config-dir-programs.yaml,
# not_in_image). The gates that switch every workload on give those workloads an image of their own, which only a render sees.
# The tag says it is the gate's; the repository stays the default's, because the platform limits refuse any other one.
OWN_TAG = ":gate-own-"


def own_image(entry):
    """An image "of one's own" for one not_in_image entry."""
    return entry["image"].rsplit(":", 1)[0] + OWN_TAG + entry["name"]


def own_images(component, root=ROOT):
    with open(os.path.join(root, "hack", "oslo-config-dir-programs.yaml")) as f:
        entries = (yaml.safe_load(f) or {}).get("not_in_image") or []
    tags = {e["image_key"]: own_image(e) for e in entries if e["chart"] == component}
    return {"images": {"tags": tags}} if tags else {}


def helm_args(chart_dir, root=ROOT):
    """["-f", file] carrying the broker's address, values_for(the chart's component) and own_images(it), or [] when there
    are none."""
    component = component_of(chart_dir)
    vals = overlay(overlay(messaging_address(component, root), values_for(component, root)), own_images(component, root))
    if not vals:
        return []
    d = tempfile.mkdtemp(prefix="gate-values-")
    _tmp.append(d)
    p = os.path.join(d, "values.yaml")
    with open(p, "w") as f:
        yaml.safe_dump(vals, f)
    return ["-f", p]
