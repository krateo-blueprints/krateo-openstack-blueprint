---
type: Log
title: status shows the sign-in level the console asks for
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Now:** `status.urlRequiresAcr` shows the sign-in level set for this console in the new `console.requiresAcr`. It is
  information for a portal and enforces nothing.
- **A gate.** `hack/validate-url-requires-acr.py` executes the expression.
- **Upgrading:** nothing to set. Empty, the default, there is no such field.
