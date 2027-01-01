{{/* Krateo. What the amphora driver needs before it can build a load balancer and neither this chart nor Octavia makes (README,
     "Octavia: what a load balancer needs"). The worker starts without it, because the API and the no-op drivers work, so
     its log names what is missing. Nothing here stops the worker. Renders nothing with another amphora driver. */}}
{{- define "octavia.amphora_check" -}}
{{- $c := .Values.conf.octavia -}}
{{- if has $c.controller_worker.amphora_driver (list "amphora_haproxy_rest_driver") -}}
{ set +x; } 2>/dev/null
missing=""
{{- range $k := list "amp_flavor_id" "amp_boot_network_list" "amp_secgroup_list" "amp_image_owner_id" }}
{{- if empty (index $c.controller_worker $k) }}
missing="$missing conf.octavia.controller_worker.{{ $k }}"
{{- end }}
{{- end }}
{{- if empty $c.health_manager.controller_ip_port_list }}
missing="$missing conf.octavia.health_manager.controller_ip_port_list"
{{- end }}
{{- range $f := list $c.certificates.ca_certificate $c.certificates.ca_private_key $c.haproxy_amphora.server_ca $c.haproxy_amphora.client_cert $c.controller_worker.client_ca }}
{{- if $f }}
[ -r {{ $f | squote }} ] || missing="$missing {{ $f }}"
{{- end }}
{{- end }}
if [ -n "$missing" ]; then
  echo "WARNING: the Octavia API answers, but no load balancer can carry traffic yet. Not set or not there:$missing" >&2
  echo "WARNING: see the README, \"Octavia: what a load balancer needs\"." >&2
fi
set -x
{{- end -}}
{{- end -}}
