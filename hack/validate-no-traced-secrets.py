#!/usr/bin/env python3
"""No chart script prints a secret through `set -x` (#617).

    hack/validate-no-traced-secrets.py [repo-root]
    hack/validate-no-traced-secrets.py --self-test

`set -x` makes bash print every command it runs, with its arguments EXPANDED, to the container's log. A password on
the command line of a traced command is therefore in the Job's or pod's log, readable by anyone who can read pod
logs, on every run. helm-toolkit's ks-domain-user.sh did exactly that with the heat, magnum and gnocchi domain users'
passwords (upstream openstack-helm 7e6928dd9 fixed one of its three lines); glance's storage-init.sh did it with a
token, the radosgw swift secret and the temp-URL key, and libvirt.sh with the Ceph cinder key.

Scanned: every shell script a chart ships, charts/helm-toolkit/templates/scripts/* and blueprints/*/chart/templates/
bin/*. Each file is read top to bottom, tracking whether tracing is on (`set -...x...` turns it on, `set +...x...`
off), joining `\\` continuations, and skipping heredoc bodies (bash does not trace them), comments and template lines.
A line run with tracing on fails when it carries a secret: an argument that takes one (`--password`, `--os-password`,
`--secret`, `--token`, an `X-Auth-Token:` header) or the expansion of a variable named like one (`*PASSWORD`,
`*PASSWD`, `*_TOKEN`, `*TMPURL_KEY`, `*_KEYRING`).

A line that is safe for a reason the scan cannot see (a function body defined while tracing is on but only ever
called with it off) carries `# trace-safe: <reason>` at its end. The reason is required.

The scan is line-based and does not follow calls, so it cannot prove a script clean; it fails the forms that leaked.
It fails with no file scanned: a gate that measures nothing must not pass.
"""
import os
import re
import sys

SECRET = re.compile(
    r"(--password[= ]|--os-password[= ]|--secret[= ]|--token[= ]|X-Auth-Token:"
    r"|\$\{?[A-Za-z_]*(?:PASSWORD|PASSWD|_TOKEN|TMPURL_KEY|_KEYRING)\b|\$\{?[a-z_]*keyring\b)")
TRACE_ON = re.compile(r"^set\s+-[A-Za-z]*x")
TRACE_OFF = re.compile(r"^set\s+\+[A-Za-z]*x")
HEREDOC = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)")
SAFE = re.compile(r"#\s*trace-safe:\s*\S")


def scan(text):
    """Findings in one script: (line number, line) for each traced line that carries a secret."""
    out, on, heredoc = [], False, None
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        full, j = lines[i], i
        while full.rstrip().endswith("\\") and j + 1 < len(lines):
            j += 1
            full = full.rstrip()[:-1] + " " + lines[j]
        s = full.strip()
        if heredoc:
            if s == heredoc:
                heredoc = None
            i = j + 1
            continue
        if not s or s.startswith("#") or s.startswith("{{"):
            i = j + 1
            continue
        if TRACE_ON.match(s):
            on = True
        elif TRACE_OFF.match(s):
            on = False
        elif on and SECRET.search(s.split(" # ")[0]) and not SAFE.search(s):
            out.append((i + 1, s[:160]))
        m = HEREDOC.search(s)
        if m:
            heredoc = m.group(1)
        i = j + 1
    return out


def files(root):
    found = []
    ht = os.path.join(root, "charts", "helm-toolkit", "templates", "scripts")
    if os.path.isdir(ht):
        found += [os.path.join(ht, f) for f in sorted(os.listdir(ht))]
    bp = os.path.join(root, "blueprints")
    for c in sorted(os.listdir(bp)) if os.path.isdir(bp) else []:
        d = os.path.join(bp, c, "chart", "templates", "bin")
        if os.path.isdir(d):
            found += [os.path.join(d, f) for f in sorted(os.listdir(d))]
    return [f for f in found if os.path.isfile(f)]


def self_test():
    cases = [
        ("traced password argument", "set -ex\nopenstack user set --password=\"${P}\" u\n", 1),
        ("tracing off around it", "set -ex\nset +x\nopenstack user set --password=\"${P}\" u\nset -x\n", 0),
        ("traced after it comes back on", "set -ex\nset +x\nset -x\nopenstack user set --password=\"${P}\" u\n", 1),
        ("continuation lines", "set -x\nopenstack user create \\\n  --domain d \\\n  --password=\"${P}\" \\\n  u\n", 1),
        ("a token header", "set -ex\ncurl -H \"X-Auth-Token: ${T}\" x\n", 1),
        ("a variable named like a password", "set -ex\nfoo \"${SERVICE_OS_PASSWORD}\"\n", 1),
        ("a keyring value", "set -ex\nmk ${CEPH_CINDER_KEYRING}\n", 1),
        ("a lowercase keyring value", "set -ex\nvirsh x --base64 \"${sec_ceph_keyring}\"\n", 1),
        ("a path variable is not a secret", "set -ex\nrm -f \"${KEYRING}\" \"${SECRET}\"\n", 0),
        ("no tracing at all", "openstack user set --password=\"${P}\" u\n", 0),
        ("a heredoc body is not traced", "set -ex\ncat > f <<EOF\npassword: ${OS_PASSWORD}\nEOF\n", 0),
        ("after the heredoc it is", "set -ex\ncat > f <<EOF\nx\nEOF\nfoo ${OS_PASSWORD}\n", 1),
        ("a comment", "set -ex\n# openstack user set --password=\"${P}\"\n", 0),
        ("marked safe with a reason", "set -ex\nvirsh s --base64 \"${sec_ceph_keyring}\" # trace-safe: called untraced\n", 0),
        ("a marker without a reason", "set -ex\nvirsh s --base64 \"${sec_ceph_keyring}\" # trace-safe:\n", 1),
        ("set -e alone does not trace", "set -e\nfoo --password=\"${P}\"\n", 0),
        ("set -eux traces", "set -eux\nfoo --password=\"${P}\"\n", 1),
    ]
    wrong = [(n, scan(t), x) for n, t, x in cases if len(scan(t)) != x]
    for n, got, x in wrong:
        print("SELF-TEST FAIL: %s: %d finding(s), want %d: %s" % (n, len(got), x, got))
    print("self-test: %d case(s), %d wrong" % (len(cases), len(wrong)))
    return 1 if wrong else 0


def main(argv):
    if "--self-test" in argv:
        return self_test()
    if self_test():
        return 1
    root = argv[1] if len(argv) > 1 else "."
    fs = files(root)
    if not fs:
        print("FAILED MEASUREMENT: no chart script found under %s, so nothing was checked" % root)
        return 2
    bad = []
    for f in fs:
        for n, line in scan(open(f, encoding="utf-8", errors="replace").read()):
            bad.append("%s:%d: run with set -x and carries a secret: %s" % (os.path.relpath(f, root), n, line))
    for b in bad:
        print("FAIL: " + b)
    if bad:
        print("Turn tracing off around it (set +x ... set -x), or mark a vetted line `# trace-safe: <reason>`.")
        return 1
    print("OK: %d chart script(s), no secret on a traced line" % len(fs))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
