---
type: Log
title: Server consoles close after 10 minutes
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Changed:** a server's console (noVNC, or the serial console) is now closed 10 minutes after its address was handed out.
  The Nova chart sets `conf.nova.consoleauth.enforce_session_timeout: true`; before, an open console stayed open. Opening the
  console again gives a new one.
- The time is `componentValues.nova.conf.nova.consoleauth.token_ttl` (default 600 seconds), and
  `enforce_session_timeout: false` restores the old behaviour. docs/configuration.md, "Server consoles close after 10
  minutes".
