---
type: Log
title: gnocchi-api starts where the container runtime sets no limit on open files
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** on nodes whose containerd has no limit on open files (`LimitNOFILE=infinity`), every gnocchi-api pod was
  OOM-killed at 1 GiB before it served a request, so gnocchi and ceilometer never became Ready.
- **Why:** gnocchi-api is the only service here that uses uWSGI's own HTTP process (`--http`). That process reserves memory
  for every connection it may open, and takes the number from the runtime: 1,073,741,816.
- **Now:** `conf.api_max_open_files` in the gnocchi chart (65536) sets it with `--max-fd`. With the same image and a
  1 GiB memory limit: OOM-killed without it, 10 MiB with it.
- **Upgrading:** nothing to set. The gnocchi-api pods restart once.
