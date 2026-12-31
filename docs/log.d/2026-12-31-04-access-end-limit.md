---
type: Log
title: A limit on how long access lasts after a sign-in is ended
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Now:** `accessEndLimitSeconds` on an `Openstack` object states how long access can last after a sign-in is ended. The
  umbrella adds up the sign-in session, the Keystone token and, with nova, the server console, and refuses an order that
  goes over the limit, naming the sum, the limit and the values to lower. It also refuses times that have no end or cannot
  be read, and an order that lets users make credentials that outlive a sign-in. docs/configuration.md,
  "accessEndLimitSeconds", says what is counted and what is not.
- Not set (the default), nothing changes.
- Only the platform may set, change or remove the field where `openstack-capabilities` is installed. The new list
  `privilegedFields.openstackKeepFields` names the fields only the platform may remove.
