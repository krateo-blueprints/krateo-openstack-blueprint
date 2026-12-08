---
type: Log
title: the credential-roots check ran against nothing in CI, and misread three roots
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Rule 4 of `validate-credentials.py` never ran in CI.** It compares the roots the latest release tag shipped with the roots the
  tree has, and finds the tag with `git tag --list '0.*'`. The `capability-roles` job checked out at depth 1, with no tags, so the
  list was empty and the rule skipped without a word.
  - **Found by:** a local run with tags failed on `openstack-credential-ceph-client-cinder`, `ceph-client-glance` and `ceph-mon-host`
    at main 23b7579, where CI was green.
- **When it did run, it was wrong.** It compared against the items left after `source: provided` ones were set aside for the checks
  that are about generated roots, so three roots still in `values.yaml` read as removed. A provided root is still a Secret name an
  install holds, so the comparison now uses every item.
- **The fix, three parts:** the comparison uses the unfiltered item set; no `0.*` tag (or a tag whose `values.yaml` cannot be read)
  is a failure that says to fetch tags, never a skip; `capability-roles` checks out with `fetch-depth: 0`.
- **The guard:** `hack/validate-credential-roots.py` plants a history where a provided root disappears after the tag (fails), a
  renamed root (fails), the same roots (passes), a repository with no tag, a tag without `values.yaml`, and a `--depth 1 --no-tags`
  clone of this tree (each fails), and this tree against its latest tag (passes).
