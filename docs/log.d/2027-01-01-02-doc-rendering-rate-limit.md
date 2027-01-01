---
type: Log
title: The documentation check no longer runs into GitHub's rate limit
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What:** `hack/check-doc-rendering.py` starts at most 140 requests a minute. When GitHub's secondary rate limit still refuses one,
  it waits 65 seconds and asks again, three times at most. A document without an answer after that is VOID, as before.
- **Why:** GitHub allows 180 of these requests a minute. With 179 documents and 2 control fixtures the last document was refused
  twice in a row, and the merge queue threw out a pull request whose other checks had passed.
- **Cost:** the check takes about a minute longer.
