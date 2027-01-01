{{/* Krateo. Ironic tells the deploy agent on a bare-metal server where its API is: [service_catalog] endpoint_override, or else
     the catalog's internal address, which only pods can resolve. "true" when the conductor drives real servers. */}}
{{- define "ironic.real_drivers" -}}
{{- range $t := splitList "," (.Values.conf.ironic.DEFAULT.enabled_hardware_types | default "" | toString) -}}
{{- if and (trim $t) (ne (trim $t) "fake-hardware") -}}true{{- end -}}
{{- end -}}
{{- end -}}

{{/* The conductor's start script: a warning when real servers would get the internal address. */}}
{{- define "ironic.agent_api_url_warning" -}}
{{- if and (include "ironic.real_drivers" .) (empty (.Values.conf.ironic.service_catalog | default dict).endpoint_override) -}}
echo "WARNING: conf.ironic.service_catalog.endpoint_override is not set. A bare-metal server is told the cluster-internal address of the Ironic API, which it cannot reach: deploying, cleaning and inspecting a real server will run into the timeout. See the README, \"Ironic: the API address a server calls\"." >&2
{{- end -}}
{{- end -}}
