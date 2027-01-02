#!/usr/bin/env python3
"""Move a vendored openstack-helm chart to the commit this repository has decided on.

    hack/revendor.py report <chart> --upstream <clone>   what a merge would do, nothing written
    hack/revendor.py merge  <chart> --upstream <clone>   do it, in this working tree
    hack/revendor.py --selftest

hack/upstream.d/<chart>.yaml records the upstream commit the chart stands on, hack/upstream-target.yaml the commit to move to
and the decisions that hold for every chart. <clone> is a git clone of openstack-helm that has both commits. After a merge the
record names the new commit; hack/validate-upstream-record.py refuses a chart without a record or with conflicts left in it.

Two halves, because the two kinds of file need different merges:

Templates and scripts go through git's own three-way merge, with renames followed (configmap-etc.yaml became secret-etc.yaml).
Conflicts stay in the files as markers, for a person to decide. Files that a record, or hack/upstream-target.yaml for all of them, lists
under `drop` are not brought in.

values.yaml is merged key by key, because ours are written with sorted keys and a text merge would conflict on every line:

    ours == base, upstream moved     take upstream's
    ours == base, upstream removed   remove
    ours != base, upstream did not   keep ours (our override)
    both moved                       CONFLICT, unless a decision in the record or the target covers the key
    ours == upstream                 nothing to do

A decision is {path, take: ours | theirs | absent} or {path, value}, with a `why`. The path is dotted, `*` matches within
and across segments, and the record's decisions come before the target's. An image tag of the target series gets the target's
date appended, so nothing floats, and one we added ourselves from the same registry moves with them. An image this repository
builds, and any other, stays as we pinned it.

Chart.yaml stays ours: its name, icon, annotations and dependencies are this repository's. Only a changed upstream appVersion
is printed.

ruamel round-trip, not yaml.safe_dump: safe_dump destroys block scalars and comments.
"""
import argparse
import fnmatch
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from ruamel.yaml import YAML
except ImportError:
    sys.exit("ruamel.yaml is required: pip install ruamel.yaml")

ROOT = Path(__file__).resolve().parent.parent
ABSENT = KeyError
# ours, or generated, or not part of what the chart renders
NOT_MERGED = {"Chart.yaml", "Chart.lock", "values.yaml", "values.schema.json", ".helmignore", "README.md"}


def yaml_rt(text=""):
    """A round-trip parser that writes the file back in the style it already has."""
    y = YAML()
    y.preserve_quotes = True
    y.allow_duplicate_keys = True  # upstream's skyline values repeat a key
    flush = re.search(r"^( *)[^\s#-][^\n]*:\n\1- ", text, re.M)  # a list at its key's own indentation
    y.indent(mapping=2, sequence=2 if flush else 4, offset=0 if flush else 2)
    y.width = 80 if re.search(r"\\\n", text) else 4096
    if re.search(r": null$", text, re.M):
        y.representer.add_representer(type(None), lambda r, _: r.represent_scalar("tag:yaml.org,2002:null", "null"))
    return y


def plain(node):
    """A copy without the comments and anchors ruamel attaches, keeping block scalars."""
    if isinstance(node, dict):
        return {k: plain(v) for k, v in node.items()}
    if isinstance(node, list):
        return [plain(v) for v in node]
    return node


def walk(node, prefix=()):
    """Yield the path of every leaf. A list is a leaf, and so is an empty mapping."""
    if isinstance(node, dict) and (node or not prefix):
        for k, v in node.items():
            yield from walk(v, prefix + (k,))
    else:
        yield prefix


def get(node, path):
    for p in path:
        if not isinstance(node, dict) or p not in node:
            return ABSENT
        node = node[p]
    return node


def put(node, path, value):
    for p in path[:-1]:
        if not isinstance(node.get(p), dict):
            node[p] = {}
        node = node[p]
    node[path[-1]] = plain(value)


def drop(node, path, theirs):
    """Remove a key, and the mappings it leaves empty unless upstream has them empty too."""
    while path:
        parent = get(node, path[:-1])
        if isinstance(parent, dict) and path[-1] in parent:
            del parent[path[-1]]
        path = path[:-1]
        if not path or get(node, path) != {} or get(theirs, path) == {}:
            return


def licence(text, upstream):
    """`text` with the licence header upstream's file starts with, when it has none: ours were once written without comments."""
    head = re.match(r"(?:#[^\n]*\n)+", upstream)
    return text if not head or "Licensed under" not in head[0] or "Licensed under" in text[:1500] else head[0] + "\n" + text


def decision(path, decisions):
    dotted = ".".join(map(str, path))
    return next((d for d in decisions if fnmatch.fnmatchcase(dotted, d["path"])), None)


def image(path, base, ours, theirs, target):
    """The image rule: (True, value) when it decides, (False, None) when the key is no image or needs a person."""
    if path[:2] != ("images", "tags"):
        return False, None
    im = target["images"]
    if theirs is ABSENT:
        if base is not ABSENT:
            return True, ABSENT
        name, found, _ = str(ours).partition(im["previous"])  # an image tag we added: the same image, moved with the others
        return True, name + im["series"] + im["suffix"] if found and name.startswith(im["registry"]) else ours
    if ours is not ABSENT and str(ours).startswith(im["own"]):
        return True, ours  # built here because upstream's cannot run; a decision in the record moves it
    if str(theirs).endswith(im["series"]):
        return True, theirs + im["suffix"]
    return (True, ours) if ours is not ABSENT else (False, None)


def merge(base, ours, theirs, decisions=(), target=None):
    """Merge into `ours`, in place. Returns {taken, removed, kept, decided, conflicts}, each a list of paths, the last
    one of (path, base, ours, theirs)."""
    out = {"taken": [], "removed": [], "kept": [], "decided": [], "conflicts": []}

    def settle(path, value, theirs_value, how):
        if value is ABSENT:
            if get(ours, path) is not ABSENT:
                drop(ours, path, theirs)
        elif get(ours, path) != value:
            put(ours, path, value)
        out[how].append(path)

    for path in sorted(set(walk(base)) | set(walk(ours)) | set(walk(theirs)), key=lambda p: tuple(map(str, p))):
        b, o, t = get(base, path), get(ours, path), get(theirs, path)
        if any(isinstance(v, dict) and v for v in (b, o, t)):
            continue  # empty in one of them, filled in another: the keys below decide
        d = decision(path, decisions)
        if d:
            settle(path, d["value"] if "value" in d else {"ours": o, "theirs": t, "absent": ABSENT}[d["take"]], t, "decided")
            continue
        if target:
            is_image, value = image(path, b, o, t, target)
            if is_image:
                if value is not o and value != o:
                    settle(path, value, t, "removed" if value is ABSENT else "taken")
                continue
        if o == t:
            continue
        if o == b:
            settle(path, t, t, "removed" if t is ABSENT else "taken")
        elif t == b:
            out["kept"].append(path)
        else:
            out["conflicts"].append((path, b, o, t))
    return out


def git(repo, *args, ok=(0,)):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if r.returncode not in ok:
        sys.exit(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def merge_files(upstream, name, base, target, chart, dropped):
    """git's merge of everything but NOT_MERGED, in a repository of its own. Returns (directory, conflicts)."""
    w = Path(tempfile.mkdtemp(prefix="revendor-"))
    git(w, "init", "-q", "-b", "base")
    git(w, "config", "user.name", "revendor")
    git(w, "config", "user.email", "revendor@example.invalid")

    def commit(message, fill):
        for x in w.iterdir():
            if x.name != ".git":
                shutil.rmtree(x) if x.is_dir() else x.unlink()
        fill()
        for rel in NOT_MERGED:
            (w / rel).unlink(missing_ok=True)
        shutil.rmtree(w / "charts", ignore_errors=True)
        git(w, "add", "-A", "-f")
        git(w, "commit", "-q", "--allow-empty", "-m", message)

    def from_upstream(rev):
        def fill():
            for line in git(upstream, "ls-tree", "-r", rev, "--", f"{name}/").decode().splitlines():
                meta, path = line.split("\t", 1)
                f = w / path[len(name) + 1:]
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(git(upstream, "cat-file", "blob", meta.split()[2]))
                f.chmod(0o755 if meta.startswith("100755") else 0o644)
        return fill

    def from_ours():
        for rel in git(ROOT, "ls-files", "--", str(chart)).decode().splitlines():
            f = w / Path(rel).relative_to(chart)
            f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, f)

    commit("base", from_upstream(base))
    git(w, "checkout", "-q", "-b", "theirs")
    commit("theirs", from_upstream(target))
    git(w, "checkout", "-q", "base")
    git(w, "checkout", "-q", "-b", "ours")
    commit("ours", from_ours)
    git(w, "-c", "merge.conflictStyle=diff3", "-c", "merge.renameLimit=5000", "merge", "--no-commit", "--no-ff", "theirs",
        ok=(0, 1))
    conflicts = [(line[:2], line[3:]) for line in git(w, "status", "--porcelain=v1").decode().splitlines()
                 if line[:2] in ("UU", "AA", "UD", "DU", "AU", "UA", "DD")]
    for pattern in dropped:
        for f in [f for f in w.rglob("*") if f.is_file() and fnmatch.fnmatchcase(str(f.relative_to(w)), pattern)]:
            f.unlink()
    return w, [c for c in conflicts if (w / c[1]).exists()]


def selftest():
    y = YAML()
    load = y.load
    # An override must survive: horizon's upstream default is a published Django SECRET_KEY, and taking it back would
    # hand everybody a signing key (#78).
    base, ours, theirs = load("a:\n  key: published\n"), load("a:\n  key: ours\n"), load("a:\n  key: published\n")
    r = merge(base, ours, theirs)
    assert ours["a"]["key"] == "ours" and r["kept"] == [("a", "key")] and not r["conflicts"], r
    # Upstream's change lands where we never overrode, and its removal too, without leaving an empty mapping behind.
    ours = load("a: 1\nb:\n  c: 1\n")
    r = merge(load("a: 1\nb:\n  c: 1\n"), ours, load("a: 2\n"))
    assert ours == {"a": 2} and r["removed"] == [("b", "c")], (ours, r)
    # Both moved, and removed there but changed here: a person decides, and nothing is written.
    for theirs in ("a: 3\n", "z: 0\n"):
        ours = load("a: 2\nz: 0\n")
        r = merge(load("a: 1\nz: 0\n"), ours, load(theirs))
        assert ours["a"] == 2 and [c[0] for c in r["conflicts"]] == [("a",)], (theirs, r)
    # Decisions: ours, theirs, absent, a value; the first that matches wins.
    ours = load("m:\n  job: true\n  a: 2\n")
    merge(load("m:\n  job: true\n  a: 1\n"), ours, load("m:\n  job: false\n  cr: true\n  ctl: true\n  a: 3\n"),
          [{"path": "m.job", "take": "ours"}, {"path": "m.ctl", "take": "absent"}, {"path": "m.a", "take": "theirs"},
           {"path": "m.*", "value": False}])
    assert ours == {"m": {"job": True, "cr": False, "a": 3}}, ours
    # A mapping that is empty on one side: its keys decide.
    ours = load("e: {}\nf:\n  x: 1\n")
    merge(load("e: {}\nf:\n  x: 1\n"), ours, load("e:\n  y: 1\nf: {}\n"))
    assert ours == {"e": {"y": 1}, "f": {}}, ours
    # Images: the target series is dated, another image stays ours, a new one without a pin is a conflict only if we differ.
    target = {"images": {"previous": ":2026.1-x", "series": ":2026.2-x", "suffix": "-28", "registry": "r/", "own": "own/"}}
    ours = load("images:\n  tags:\n    api: r/k:2026.1-x-1\n    dep: r/dep:v1\n    gone: r/g:v2\n    added: r/k:2026.1-x-1\n"
                "    built: own/k:2026.1-x-1\n    other: q/k:v1\n")
    r = merge(load("images:\n  tags:\n    api: r/k:2026.1-x\n    dep: r/dep:latest\n    gone: r/g:v1\n    built: r/b:2026.1-x\n"), ours,
              load("images:\n  tags:\n    api: r/k:2026.2-x\n    dep: r/dep:newest\n    built: r/b:2026.2-x\n"), (), target)
    assert ours["images"]["tags"] == {"api": "r/k:2026.2-x-28", "dep": "r/dep:v1", "added": "r/k:2026.2-x-28",
                                      "built": "own/k:2026.1-x-1", "other": "q/k:v1"} and not r["conflicts"], (ours, r)
    # The licence header of upstream's file comes back once, and a comment that is no licence stays away.
    head = "# Licensed under X\n# more\n"
    assert licence("a: 1\n", head + "\na: 1\n") == head + "\na: 1\n" == licence(head + "\na: 1\n", head + "\nb: 1\n")
    assert licence("a: 1\n", "# a comment\na: 1\n") == "a: 1\n"
    print("selftest: overrides kept, upstream's changes and removals taken, conflicts reported, decisions and images applied")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", choices=["report", "merge"])
    ap.add_argument("chart", nargs="?")
    ap.add_argument("--upstream", help="a clone of openstack-helm")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not (a.command and a.chart and a.upstream):
        ap.error("a command, a chart and --upstream are required")

    y = yaml_rt()
    target = y.load((ROOT / "hack/upstream-target.yaml").read_text())
    record_path = ROOT / "hack/upstream.d" / f"{a.chart}.yaml"
    record_text = record_path.read_text()
    record = y.load(record_text)
    chart, name, base = Path(record["chart"]), record["upstream"], record["commit"]
    print(f"{a.chart}: {base[:9]} -> {target['commit'][:9]}")

    left = 0
    values = ROOT / chart / "values.yaml"
    if values.is_file():
        text = values.read_text()
        yv = yaml_rt(text)
        ours = yv.load(text)
        b, t = (yaml_rt().load(git(a.upstream, "show", f"{rev}:{name}/values.yaml").decode())
                for rev in (base, target["commit"]))
        r = merge(b, ours, t, list(record.get("values") or []) + list(target.get("values") or []), target)
        print("  values: " + ", ".join(f"{len(v)} {k}" for k, v in r.items()))
        for k in ("taken", "removed", "kept", "decided") if a.command == "report" else ():
            for path in r[k]:
                print(f"    {k:8} {'.'.join(map(str, path))}")
        for path, *three in r["conflicts"]:
            print(f"    CONFLICT {'.'.join(map(str, path))}")
            for who, v in zip(("base", "ours", "theirs"), three):
                print(f"      {who:7}{'absent' if v is ABSENT else repr(plain(v))[:300]}")
        left += len(r["conflicts"])
        if a.command == "merge":
            with values.open("w") as f:
                yv.dump(ours, f)
            values.write_text(licence(values.read_text(), git(a.upstream, "show", f"{target['commit']}:{name}/values.yaml").decode()))

    merged, conflicts = merge_files(a.upstream, name, base, target["commit"], chart,
                                    [d["path"] for r in (record, target) for d in r.get("drop") or []])
    for code, path in conflicts:
        f = merged / path
        what = {"UD": "removed upstream, changed here", "DU": "removed here, changed upstream"}.get(code) \
            or f"{f.read_text(errors='replace').count('<<<<<<< ')} conflicts"
        print(f"    CONFLICT {path}: {what}")
    left += len(conflicts)
    app = [re.search(r"^appVersion:\s*(.*)$", git(a.upstream, "show", f"{rev}:{name}/Chart.yaml").decode(), re.M)
           for rev in (base, target["commit"])]
    if all(app) and app[0][1] != app[1][1]:
        print(f"  upstream's appVersion: {app[0][1]} -> {app[1][1]}")

    if a.command == "merge":
        for rel in git(ROOT, "ls-files", "--", str(chart)).decode().splitlines():
            if str(Path(rel).relative_to(chart)) not in NOT_MERGED:
                (ROOT / rel).unlink(missing_ok=True)
        for f in merged.rglob("*"):
            rel = f.relative_to(merged)
            if f.is_file() and rel.parts[0] != ".git":
                (ROOT / chart / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(f, ROOT / chart / rel)
        new = re.sub(r"(?m)^commit: .*$", f"commit: {target['commit']}", record_text)
        new = re.sub(r"(?m)^date: .*$", f'date: "{target["date"]}"', new)
        record_path.write_text(re.sub(r"(?m)^basis: .*$", "basis: merged", new))
        print(f"  written, {record_path.relative_to(ROOT)} too")
    shutil.rmtree(merged)
    print(f"  {left} left for a person" if left else "  nothing left for a person")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
