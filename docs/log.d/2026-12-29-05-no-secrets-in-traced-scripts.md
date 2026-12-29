---
type: Log
title: Chart scripts no longer trace commands that carry credentials
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Now:** chart scripts turn command tracing off around every command that carries a credential, as ks-user.sh
  already did.
- **Also:** hack/validate-no-traced-secrets.py, a check in CI, keeps it that way.
