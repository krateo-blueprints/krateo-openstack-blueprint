#!/usr/bin/env python3
"""zaqar authenticates every request, and the chart refuses to render one that does not (GHSA-323x-mwjm-3gg8).

    hack/validate-zaqar-auth.py [repo-root]

Zaqar installs no token check unless [DEFAULT] auth_strategy is keystone (its own default is empty), and then answers for whichever
project a request names. Up to 0.3.74 the chart never set it, and gave keystone_authtoken no auth_url, without which the check
cannot start. Rendered at its defaults, zaqar.conf must have auth_strategy = keystone, and auth_url and www_authenticate_uri
naming the internal Keystone; with any other auth_strategy, empty included, the render must be refused with the reason.

Fails when helm or PyYAML is missing.
"""
import base64
import configparser
import os
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
WHY = "zaqar-api answers requests without a token"


def conf(docs):
    for d in docs:
        if d and d.get("kind") == "Secret" and "zaqar.conf" in (d.get("data") or {}):
            p = configparser.RawConfigParser(strict=False, default_section="\0none", interpolation=None)
            p.read_string(base64.b64decode(d["data"]["zaqar.conf"]).decode())
            return {(s, o): v for s in p.sections() for o, v in p.items(s)}
    return None


def main():
    if shutil.which("helm") is None:
        print("FAILED MEASUREMENT: helm not on PATH, so nothing was rendered")
        return 2
    fails = []
    with tempfile.TemporaryDirectory() as tmp:
        w = os.path.join(tmp, "zaqar")
        shutil.copytree(os.path.join(ROOT, "blueprints", "zaqar", "chart"), w)
        cy = os.path.join(w, "Chart.yaml")
        text = open(cy).read()
        open(cy, "w").write(text.replace("CHART_VERSION", "0.0.0-gate"))
        os.makedirs(os.path.join(w, "charts"), exist_ok=True)
        if not os.path.isdir(os.path.join(w, "charts", "helm-toolkit")):
            shutil.copytree(os.path.join(ROOT, "charts", "helm-toolkit"), os.path.join(w, "charts", "helm-toolkit"))

        def helm(*extra):
            return subprocess.run(["helm", "template", "zaqar", w, "--namespace", "openstack"] + list(extra), capture_output=True, text=True)
        r = helm()
        c = conf(list(yaml.safe_load_all(r.stdout))) if r.returncode == 0 else None
        if c is None:
            print("FAIL: zaqar renders no zaqar.conf: %s" % r.stderr.strip()[-300:])
            return 1
        if c.get(("DEFAULT", "auth_strategy")) != "keystone":
            fails.append("[DEFAULT] auth_strategy is %r, want 'keystone'" % c.get(("DEFAULT", "auth_strategy")))
        for o in ("auth_url", "www_authenticate_uri"):
            got = c.get(("keystone_authtoken", o)) or ""
            if urlsplit(got)[:2] != ("http", "keystone-api.openstack.svc.cluster.local:5000"):
                fails.append("[keystone_authtoken] %s is %r, want the internal Keystone" % (o, got))
        for v in ("null", "noauth", ""):
            r = helm("--set", "conf.zaqar.DEFAULT.auth_strategy=%s" % v)
            if r.returncode == 0 or WHY not in r.stderr:
                fails.append("auth_strategy=%r: %s" % (v, "rendered" if r.returncode == 0 else "refused for another reason: " + r.stderr.strip()[-200:]))
    for f in fails:
        print("FAIL: " + f)
    print("zaqar's token check: 3 settings rendered, 3 refusals; %d failure(s)" % len(fails))
    return 1 if fails else 0


sys.exit(main())
