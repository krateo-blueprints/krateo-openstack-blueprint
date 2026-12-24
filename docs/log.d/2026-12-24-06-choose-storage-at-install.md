---
type: Log
title: One set of install steps, and what must be chosen at install
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **README:** changing `storage.backend` or adding `external` on a running install isn't tested and isn't supported, and the
  README now says so ([#517](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/517)).
- **Quickstarts:** the install steps are only in the README now, with the versions the release was run on. The quickstarts for kind
  and GKE hold what is special about each and point there; their own old copies are gone
  ([#226](https://github.com/krateo-blueprints/krateo-openstack-blueprint/issues/226)).
