---
type: Log
title: A server console closes when its session time ends
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Now:** nova sets `[consoleauth] enforce_session_timeout = true`. The console proxies (noVNC, SPICE, serial) close
  an open connection `token_ttl` seconds (600 by default) after the console address was issued.
- **After updating:** an open console is closed when that time is reached; open it again for a new session. For longer
  sessions set `conf.nova.consoleauth.token_ttl`; to keep consoles open set
  `conf.nova.consoleauth.enforce_session_timeout: false` (docs/configuration.md, "Server console sessions").
