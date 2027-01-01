{{/*
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

   http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/}}

{{/*
abstract: |
  A sitecustomize.py that makes Python start worker processes with fork again. Python 3.14 changed the default to
  forkserver. Contains no template directives: the rendered text is the Python.
usage: |
  sitecustomize.py: |
  {{- include "helm-toolkit.scripts.python_fork" . | indent 4 }}
  with helm-toolkit.snippets.python_fork_env and helm-toolkit.snippets.python_fork_mount in the container.
*/}}

{{- define "helm-toolkit.scripts.python_fork" }}
"""Start worker processes with fork, Python's default on Linux before 3.14.

cotyledon 2.2.0 takes the interpreter's default, and aodh, ceilometer and cloudkitty 2026.2 do not choose one. With
forkserver, the default since 3.14:
  - a worker that ends is never started again: it is a child of the fork server, so the master gets no SIGCHLD, the
    only thing its supervisor waits for;
  - a worker has none of what main() set up: no logging handler, so nothing below WARNING is printed, and not the
    messaging exchange the service sets for itself.
Python imports this file at start, from PYTHONPATH. nova, octavia, ironic and oslo.service 2026.2 choose fork themselves:
hack/process-start.yaml has every program.
No longer needed once cotyledon does: https://github.com/sileht/cotyledon/pull/94
"""
import multiprocessing

multiprocessing.set_start_method("fork")
{{- end }}
