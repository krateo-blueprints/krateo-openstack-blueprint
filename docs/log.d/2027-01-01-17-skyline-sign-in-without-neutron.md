---
type: Log
title: Skyline signs people in on a platform without Neutron
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Skyline signs people in on a platform without Neutron.** At every sign-in its API asks Neutron for its extensions. When
  Keystone's catalog had no network service, it answered 401 to the right password, as if the password were wrong. It now
  goes on without extensions. A Neutron that is in the catalog but does not answer still makes the sign-in fail, as upstream.
