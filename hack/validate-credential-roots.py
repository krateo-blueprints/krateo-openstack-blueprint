#!/usr/bin/env python3
"""The credential-roots check (hack/credential_roots.py, check 4 of validate-credentials.py) catches what it claims.

It compared the latest tag's shipped roots against the items left AFTER `source: provided` ones were set aside, so it
read three roots that were never removed as removed; and with no `0.*` tag visible, which is every CI checkout without
fetch-depth 0, it skipped without a word. Cases, each against a real git history:

  planted    a provided item that disappears between the last tag and HEAD FAILS, naming it
  renamed    a root renamed between the tag and HEAD FAILS
  kept       the same roots, provided ones included, PASS (positive control: the planted failure is the removal, not the
             presence of a provided item)
  no tag     a repository with no `0.*` tag FAILS with the "fetch tags" message
  no values  a tag whose values.yaml is missing FAILS
  shallow    a --depth 1 --no-tags clone of this repository FAILS with the "fetch tags" message
  tree       this tree's roots against this tree's latest tag PASS (needs tags: without them it fails, correctly)

Exits non-zero when any case is wrong, and when it ran no case.
"""
import os
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hack"))
import credential_roots  # noqa: E402

VALUES = "blueprints/openstack/chart/values.yaml"
bad, ran = [], 0


def runner(repo):
    def git(*args):
        r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True)
        return r.returncode, r.stdout
    return git


def values(secrets_provided):
    items = []
    for name, provided in secrets_provided:
        i = {"id": name, "secret": "openstack-credential-" + name}
        if provided:
            i["source"] = "provided"
        items.append(i)
    return yaml.safe_dump({"credentials": {"items": items}})


def repo(tmp, name, tagged, with_values=True):
    d = os.path.join(tmp, name)
    os.makedirs(os.path.join(d, os.path.dirname(VALUES)))
    git = runner(d)
    git("init", "-q")
    git("config", "user.email", "gate@example.invalid")
    git("config", "user.name", "gate")
    if with_values:
        open(os.path.join(d, VALUES), "w").write(values([("admin", False), ("ceph-mon-host", True)]))
    else:
        open(os.path.join(d, "README"), "w").write("x\n")
    git("add", "-A")
    git("commit", "-q", "-m", "first")
    if tagged:
        git("tag", "0.1.0")
    return d, git


def secrets_of(path):
    items = (yaml.safe_load(open(path)).get("credentials") or {}).get("items") or []
    return {i["secret"] for i in items}


def expect(label, got, want_fail, needle=None):
    global ran
    ran += 1
    ok = bool(got) == want_fail and (not needle or any(needle in m for m in got))
    print("%s %s -> %s" % ("ok  " if ok else "FAIL", label, got[0][:110] if got else "pass"))
    if not ok:
        bad.append(label)


tmp = tempfile.mkdtemp(prefix="credroots-")
try:
    d, git = repo(tmp, "planted", True)
    now = {"openstack-credential-admin"}
    expect("planted: a provided item gone since the tag", credential_roots.check(git, now, yaml.safe_load), True,
           "openstack-credential-ceph-mon-host shipped in 0.1.0")
    expect("renamed: a root renamed since the tag", credential_roots.check(
        git, {"openstack-credential-admin2", "openstack-credential-ceph-mon-host"}, yaml.safe_load), True,
        "openstack-credential-admin shipped in 0.1.0")
    expect("kept: every root, provided included", credential_roots.check(
        git, {"openstack-credential-admin", "openstack-credential-ceph-mon-host"}, yaml.safe_load), False)
    d2, git2 = repo(tmp, "notag", False)
    expect("no tag: nothing to compare", credential_roots.check(git2, now, yaml.safe_load), True, "fetch tags")
    d3, git3 = repo(tmp, "novalues", True, with_values=False)
    expect("no values: the tag has no values.yaml", credential_roots.check(git3, now, yaml.safe_load), True,
           "cannot read")
    shallow = os.path.join(tmp, "shallow")
    r = subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-tags", "file://" + ROOT, shallow],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("FAILED MEASUREMENT: cannot make a shallow clone of %s: %s" % (ROOT, r.stderr.strip()))
        sys.exit(2)
    expect("shallow: a --depth 1 --no-tags clone of this tree", credential_roots.check(
        runner(shallow), secrets_of(os.path.join(ROOT, VALUES)), yaml.safe_load), True, "fetch tags")
    expect("tree: this tree's roots against its latest tag", credential_roots.check(
        runner(ROOT), secrets_of(os.path.join(ROOT, VALUES)), yaml.safe_load), False)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if ran == 0:
    print("FAILED MEASUREMENT: no case ran")
    sys.exit(2)
if bad:
    print("FAIL: %d of %d case(s) wrong: %s" % (len(bad), ran, "; ".join(bad)))
    sys.exit(1)
print("OK: %d credential-roots case(s)" % ran)
