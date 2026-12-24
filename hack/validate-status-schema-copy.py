#!/usr/bin/env python3
"""hack/umbrella-crd-size/status.schema.json is core-provider's own file, of a version at least as new as the documented one.

    hack/validate-status-schema-copy.py [repo-root]

The size gate (hack/umbrella-crd-size) adds core-provider's status schema to the umbrella's CRD. Its copy was of 2.13.72 for
months, 7,011 bytes, while 2.13.187's had grown to 23,926: a copy that lags makes the gate measure too little (#221). So:

  1. hack/umbrella-crd-size/core-provider-version names one release, X.Y.Z;
  2. the copy is byte-equal to core-provider's file at that tag (downloaded; a failed download fails, it never skips);
  3. no core-provider version that README.md or docs/*.md names is newer than it. So whoever documents a run on a newer
     core-provider updates the copy in the same change.

To update: write the new version into core-provider-version, then run this with --write, and set plumbing in
hack/umbrella-crd-size/go.mod to the version in core-provider's go/core-provider/go.mod at that tag.
"""
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch import get  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
ROOT = os.path.abspath(args[0] if args else ".")
DIR = os.path.join(ROOT, "hack/umbrella-crd-size")
URL = ("https://raw.githubusercontent.com/krateo-platformops/core-provider/%s/go/core-provider/internal/tools/crd/generation/"
       "statics/status.schema.json")
NAMED = re.compile(r"core-provider[^0-9\n]{0,20}(\d+)\.(\d+)\.(\d+)")


def key(v):
    return tuple(int(x) for x in v.split("."))


def newest_named(texts):
    """(version, file) of the newest core-provider release the documents name."""
    found = [(tuple(int(x) for x in m.groups()), name) for name, text in texts for m in NAMED.finditer(text)]
    return max(found) if found else None


def problems(version, copy, upstream, newest):
    out = []
    if copy != upstream:
        out.append("hack/umbrella-crd-size/status.schema.json (%d bytes) is not core-provider %s's file (%d bytes)"
                   % (len(copy), version, len(upstream)))
    if newest[0] > key(version):
        out.append("%s names core-provider %s, newer than the copy's %s: update the copy (see this file's header)"
                   % (newest[1], ".".join(map(str, newest[0])), version))
    return out


def main():
    version = open(os.path.join(DIR, "core-provider-version")).read().strip()
    if not re.match(r"^\d+\.\d+\.\d+$", version):
        print("FAIL: core-provider-version is not a release: %r" % version)
        return 1
    upstream, path = get(URL % version), os.path.join(DIR, "status.schema.json")
    if "--write" in sys.argv:
        open(path, "wb").write(upstream)
        print("wrote core-provider %s's status schema, %d bytes" % (version, len(upstream)))
    copy = open(path, "rb").read()
    files = [os.path.join(ROOT, "README.md")] + sorted(glob.glob(os.path.join(ROOT, "docs/*.md")))
    newest = newest_named([(os.path.relpath(f, ROOT), open(f, encoding="utf-8").read()) for f in files])
    if newest is None:
        print("FAILED MEASUREMENT: no document names a core-provider version, so nothing was compared")
        return 2
    found = problems(version, copy, upstream, newest)
    for f in found:
        print("FAIL: " + f)
    if found:
        return 1
    # Each defect must be caught, or the OK above means nothing.
    later = ((newest[0][0], newest[0][1], key(version)[2] + 1), "README.md")
    for name, got in (("a changed copy", problems(version, copy + b" ", upstream, newest)),
                      ("a document naming a newer version", problems(version, copy, upstream, later)),
                      ("a version 9 read as newer than 10", [] if newest_named([("a", "core-provider 2.13.9"), ("b", "core-provider 2.13.10")])[1] == "b" else ["x"])):
        caught = bool(got) if not name.startswith("a version") else not got
        print("    %-36s %s" % (name, "caught" if caught else "NOT CAUGHT"))
        if not caught:
            return 1
    print("OK: the status schema is core-provider %s's own; the newest version the documents name is %s (%s)"
          % (version, ".".join(map(str, newest[0])), newest[1]))
    return 0


sys.exit(main())
