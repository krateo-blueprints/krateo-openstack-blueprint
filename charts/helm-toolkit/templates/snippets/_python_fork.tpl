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
  For a container whose program starts its workers with cotyledon: the environment variable and the mount that make
  Python read helm-toolkit.scripts.python_fork. hack/validate-cotyledon-fork.py checks that every such container has both.
usage: |
  env:
  {{ include "helm-toolkit.snippets.python_fork_env" . | indent 12 }}
  volumeMounts:
  {{ tuple "aodh-bin" | include "helm-toolkit.snippets.python_fork_mount" | indent 12 }}
*/}}

{{- define "helm-toolkit.snippets.python_fork_env" -}}
- name: PYTHONPATH
  value: /opt/python-fork
{{- end -}}

{{- define "helm-toolkit.snippets.python_fork_mount" -}}
- name: {{ index . 0 }}
  mountPath: /opt/python-fork/sitecustomize.py
  subPath: sitecustomize.py
  readOnly: true
{{- end -}}
