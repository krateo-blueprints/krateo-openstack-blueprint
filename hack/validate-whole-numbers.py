#!/usr/bin/env python3
"""A number means the same whether it is a chart default or comes from a Composition (#311).

    hack/validate-whole-numbers.py [repo-root]

helm reads the numbers of a values file as decimals (float64). On a cluster, core-provider passes the numbers of a
Composition's spec as whole numbers (int64). A template that only copes with the first kind works in `helm template` and
breaks on the cluster: printf "%1.f" turned the public port 443 into the text %!f(int64=443), Keystone refused the
address, and every install with publicEndpoints stopped there.

  1. Each component chart is rendered twice: with its defaults, and with every whole-number default given again through
     --set, which helm reads as int64. Both renders must succeed and be the same, byte for byte.
  2. The same comparison on keystone with the old printf put back must report a difference: the check sees the defect.

Fails when helm or PyYAML is missing, when a chart does not render, and when no number was compared.
"""
import difflib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

HERE = os.path.dirname(os.path.abspath(__file__))
NOW = '{{- printf "%d" (int64 $endpointPort) -}}'
OLD = '{{- printf "%1.f" $endpointPort -}}'


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


gate_values = load("gate_values")


def numbers(value, path=()):
    """Every whole number reached through maps only: --set would replace a list, not one entry of it."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from numbers(v, path + (str(k),))
    elif isinstance(value, int) and not isinstance(value, bool):
        yield path, value


def stage(src, tmp, name, toolkit):
    w = os.path.join(tmp, name)
    shutil.copytree(src, w)
    cy = os.path.join(w, "Chart.yaml")
    with open(cy) as f:
        txt = f.read()
    with open(cy, "w") as f:
        f.write(txt.replace("CHART_VERSION", "0.0.0-gate"))
    if "helm-toolkit" in txt and not os.path.exists(os.path.join(w, "charts", "helm-toolkit")):
        os.makedirs(os.path.join(w, "charts"), exist_ok=True)
        shutil.copytree(toolkit, os.path.join(w, "charts", "helm-toolkit"))
    return w


def render(chart, name, *extra):
    r = subprocess.run(["helm", "template", name, chart, "--namespace", "openstack", "--kube-version", "1.36.0",
                        *gate_values.helm_args(chart), *extra], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def compare(chart, name):
    """(numbers compared, [problems])"""
    with open(os.path.join(chart, "values.yaml")) as f:
        found = list(numbers(yaml.safe_load(f) or {}))
    sets = []
    for path, n in found:
        key = ".".join(re.sub(r"([\\.,=\[\]{}])", r"\\\1", k) for k in path)
        sets += ["--set", "%s=%d" % (key, n)]
    rc, plain, err = render(chart, name)
    if rc:
        return 0, ["%s does not render with its defaults: %s" % (name, err.strip()[:300])]
    rc, whole, err = render(chart, name, *sets)
    if rc:
        return len(found), ["%s renders with its defaults, and not when the same numbers are whole numbers, as on a "
                            "cluster: %s" % (name, err.strip()[:300])]
    diff = [l for l in difflib.unified_diff(plain.splitlines(), whole.splitlines(), lineterm="", n=0)
            if l[:1] in "+-" and l[:3] not in ("+++", "---")]
    if diff:
        return len(found), ["%s renders differently when the same numbers are whole numbers, as on a cluster:\n      %s"
                            % (name, "\n      ".join(l[:200] for l in diff[:6]))]
    return len(found), []


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
    if not shutil.which("helm"):
        print("FAILED MEASUREMENT: helm unavailable, so nothing was checked")
        return 2
    bp, toolkit = os.path.join(root, "blueprints"), os.path.join(root, "charts", "helm-toolkit")
    names = [n for n in sorted(os.listdir(bp)) if n != "openstack" and
             os.path.isfile(os.path.join(bp, n, "chart", "values.yaml"))]
    failures, total = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        charts = [(stage(os.path.join(bp, n, "chart"), tmp, n, toolkit), n) for n in names]
        with ThreadPoolExecutor(4) as ex:
            for n, problems in ex.map(lambda c: compare(*c), charts):
                total += n
                failures += problems

        broken = stage(os.path.join(bp, "keystone", "chart"), tmp, "keystone-old-printf", toolkit)
        lookup = os.path.join(broken, "charts", "helm-toolkit", "templates", "endpoints", "_endpoint_port_lookup.tpl")
        with open(lookup) as f:
            txt = f.read()
        if txt.count(NOW) != 1:
            print("FAILED MEASUREMENT: %s no longer holds the line the self-test replaces" % os.path.basename(lookup))
            return 2
        with open(lookup, "w") as f:
            f.write(txt.replace(NOW, OLD))
        if not compare(broken, "keystone")[1]:
            failures.append("the old printf was put back into keystone and the comparison reported nothing")
    if not total:
        failures.append("no number was compared")
    print("compared: %d number(s) in %d chart(s)" % (total, len(names)))
    if failures:
        print("FAIL (%d):" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("OK: every chart renders the same from decimals and from whole numbers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
