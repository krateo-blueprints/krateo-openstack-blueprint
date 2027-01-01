#!/usr/bin/env python3
"""Trivy's CRITICAL and HIGH findings of the images hack/image-build.py --build has just built, beside those they replace.

    hack/scan-image-build.py [repo-root]     after `image-build.py . --build`, on the same machine (image-build.yaml, pull requests)

For every entry of hack/image-build.yaml with a local build: the build, upstream's image (`replaces`) and the image of the same
repository the charts run today (hack/images.yaml). It reports, so that a reviewer sees the difference before anything is
published; the rule on CRITICAL findings applies when a chart moves to the image (hack/check-image-cves.py). A scan that gives no
result fails. The scanner's version and digest are image-scan.yaml's, so the two cannot drift apart.
"""
import collections
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request

import yaml


def scanner(root, tmp):
    wf = open(os.path.join(root, ".github", "workflows", "image-scan.yaml")).read()
    version = re.search(r"^  TRIVY_VERSION: (\S+)$", wf, re.M).group(1)
    digest = re.search(r"^  TRIVY_SHA256: ([0-9a-f]{64})$", wf, re.M).group(1)
    url = "https://github.com/aquasecurity/trivy/releases/download/v%s/trivy_%s_Linux-64bit.tar.gz" % (version, version)
    path = os.path.join(tmp, "trivy.tgz")
    urllib.request.urlretrieve(url, path)
    got = hashlib.sha256(open(path, "rb").read()).hexdigest()
    if got != digest:
        sys.exit("FAIL: Trivy %s has digest %s, image-scan.yaml pins %s" % (version, got, digest))
    subprocess.run(["tar", "-xzf", path, "-C", tmp, "trivy"], check=True)
    return os.path.join(tmp, "trivy")


def scan(trivy, tmp, image, source):
    """The findings, or None when three attempts gave no result (a layer download can be cut short)."""
    out = os.path.join(tmp, "report.json")
    for _ in range(3):
        if os.path.exists(out):
            os.remove(out)
        r = subprocess.run([trivy, "image", image, "--cache-dir", os.path.join(tmp, "cache"), "--image-src", source, "--platform", "linux/amd64",
                            "--scanners", "vuln", "--severity", "CRITICAL,HIGH", "--timeout", "30m", "--quiet", "--format", "json", "--output", out])
        if r.returncode == 0 and os.path.exists(out):
            results = json.load(open(out)).get("Results")
            if results:
                return {(v["Severity"], v["VulnerabilityID"], v["PkgName"], v["InstalledVersion"], v.get("FixedVersion") or "-")
                        for x in results for v in x.get("Vulnerabilities") or []}
    return None


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
    builds = yaml.safe_load(open(os.path.join(root, "hack", "image-build.yaml")))["builds"]
    run = [e["image"] for e in yaml.safe_load(open(os.path.join(root, "hack", "images.yaml")))["images"]]
    bad, scanned = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        trivy = scanner(root, tmp)
        # The last entry of a name is the one a run builds: the earlier ones are published already.
        for name, b in {b["name"]: b for b in builds}.items():
            local = "krateo-build/%s:check" % name
            if subprocess.run(["docker", "image", "inspect", local], capture_output=True).returncode != 0:
                continue
            scanned += 1
            repo = b["target"].rsplit(":", 1)[0]
            print("== %s" % b["target"], flush=True)
            for image, source in [(local, "docker"), (b.get("from") or b["replaces"], "remote")] + [(i, "remote") for i in run if i.rsplit(":", 1)[0] == repo]:
                found = scan(trivy, tmp, image, source)
                if found is None:
                    bad.append("%s: no scan result" % image)
                    continue
                c = collections.Counter(f[0] for f in found)
                print("   %s: CRITICAL %d, HIGH %d" % (image, c["CRITICAL"], c["HIGH"]), flush=True)
                for f in sorted(found):
                    if f[0] == "CRITICAL":
                        print("      %s %s %s %s (fixed in: %s)" % f)
    for x in bad:
        print("FAIL: " + x)
    print("%d image(s) built in this run and scanned" % scanned)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
