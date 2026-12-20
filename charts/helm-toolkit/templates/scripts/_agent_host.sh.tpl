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
  The one rule every agent that derives its OpenStack `host` from the node's FQDN uses:
  the FQDN, else the Kubernetes node name.

  Inside a tenant's virtual cluster (vcluster) the synced hostNetwork pod has dnsPolicy None
  and only the `*.cluster.local` search domains, so the node's own search domains are gone and
  `hostname --fqdn` prints nothing. The OVS agent then wrote `host = ` and crash-looped with
  "is not a valid host address". The names must also agree across services on one node
  (neutron's agent host and nova-compute's host are matched for port binding), so nova,
  neutron, manila and libvirt all include this one template and none has a copy.

  Sets `agent_host`:
    1. `hostname --fqdn`, when it prints a non-empty value. Where that works the result is
       exactly what the scripts computed before, so running agents keep their names;
    2. else $NODE_NAME, the Kubernetes node name (the container needs the env entry from
       helm-toolkit.snippets.agent_host_env, spec.nodeName through the downward API);
    3. else the script stops with a message naming both sources.
  One line says which source was used.

  The only place `hostname --fqdn` may appear in a chart template is this file
  (hack/validate-agent-host.py).

values: |
  None.

usage: |
  {{ include "helm-toolkit.scripts.agent_host" . }}
  host = ${agent_host}
*/}}
{{- define "helm-toolkit.scripts.agent_host" -}}
{{`
agent_host=$(hostname --fqdn 2>/dev/null || true)
if [ -n "${agent_host}" ]; then
  echo "agent host: ${agent_host} (from hostname --fqdn)"
else
  agent_host="${NODE_NAME:-}"
  if [ -z "${agent_host}" ]; then
    echo "agent host: cannot derive a host name: hostname --fqdn printed nothing and NODE_NAME (the Kubernetes node name, spec.nodeName) is empty or unset" >&2
    exit 1
  fi
  echo "agent host: ${agent_host} (hostname --fqdn printed nothing; using the Kubernetes node name from NODE_NAME)"
fi
`}}
{{- end }}

{{/*
abstract: |
  The env entry a container needs for helm-toolkit.scripts.agent_host's second source: the
  Kubernetes node name as NODE_NAME. Indent it into the container's `env:` list.

usage: |
  env:
{{ include "helm-toolkit.snippets.agent_host_env" . | indent 4 }}
*/}}
{{- define "helm-toolkit.snippets.agent_host_env" -}}
- name: NODE_NAME
  valueFrom:
    fieldRef:
      fieldPath: spec.nodeName
{{- end }}
