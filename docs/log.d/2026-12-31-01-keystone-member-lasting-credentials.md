---
type: Log
title: Who may create application and EC2 credentials
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Who may create application and EC2 credentials.** keystone's new value `oidc.memberLastingCredentials`: `false` lets
  only administrators create application credentials, EC2 credentials and one-time-password seeds. The default, `true`,
  changes nothing. Trusts are not covered, because Heat creates one for a stack (`docs/configuration.md`, keystone).
