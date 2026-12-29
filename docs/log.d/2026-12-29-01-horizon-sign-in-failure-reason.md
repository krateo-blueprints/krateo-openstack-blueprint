---
type: Log
title: Horizon logs why a sign-in failed
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Horizon logs why a sign-in failed.** openstack_auth dropped the Keystone error behind a failed sign-in: "Unable to retrieve authorized domains." kept no cause, and a failed WebSSO sign-in logged nothing at all. Horizon now writes one WARNING line per failed sign-in with the flow (websso or password) and the chain of causes, for example a connection Keystone closed. Token-shaped text is replaced; the password and the user name are never logged. Nothing else changes: the same exception reaches the login page, nothing is retried, no request is added.
