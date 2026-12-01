"""Check 4 of hack/validate-credentials.py: the roots the latest release tag shipped are still items.

Its own module so hack/validate-credential-roots.py can drive it with a planted history; validate-credentials.py runs
at import and cannot be imported. Stdlib only apart from the YAML loader its caller passes in.

The comparison is against EVERY item in the umbrella's values.yaml, `source: provided` ones included. The other checks
in validate-credentials.py set those aside (they are copies of keys Ceph mints, and have no generator), which is right
for them; but a provided item is still a root Secret name an install holds, and dropping or renaming one orphans it the
same way. Filtering it out here read all three of 0.3.74's provided roots as removed.

A gate with no input fails: with no `0.*` tag visible, or a tag whose values.yaml cannot be read, nothing is compared,
so the answer is a failure, never a pass. CI's checkout must fetch tags (lint.yaml capability-roles: fetch-depth 0).
"""

NO_TAG = "roots: no release tag visible (git tag --list '0.*' is empty), so no shipped root can be compared; fetch tags"


def check(git, current_secrets, load_yaml):
    """Failure messages. git(*args) -> (returncode, stdout); current_secrets: every item's Secret name at HEAD."""
    rc, tags = git("tag", "--list", "0.*", "--sort=-v:refname")
    names = tags.split() if rc == 0 else []
    if not names:
        return [NO_TAG]
    latest = names[0]
    rc, old = git("show", "%s:blueprints/openstack/chart/values.yaml" % latest)
    if rc != 0:
        return ["roots: cannot read blueprints/openstack/chart/values.yaml at %s, so no shipped root can be compared" % latest]
    items = ((load_yaml(old) or {}).get("credentials") or {}).get("items") or []
    shipped = {i["secret"] for i in items}
    if not shipped:
        return ["roots: %s shipped no credentials.items, so nothing was compared; the check had no input" % latest]
    gone = sorted(shipped - set(current_secrets))
    if not gone:
        print("  4: all %d root(s) %s shipped are still items (compared against %s)" % (len(shipped), latest, latest))
    return ["roots: %s shipped in %s and is no longer an item; every install running %s holds its live password there"
            % (g, latest, latest) for g in gone]
