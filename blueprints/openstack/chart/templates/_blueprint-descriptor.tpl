{{- /*
The published blueprintContract as JSON, or nothing when this installation has no address for the console.

The descriptor is published whole or not at all: contract v2 requires sso.deepLink and the address of the logout mode
(backchannelLogoutUrl, or sloUrl with saml-slo). See templates/blueprint-descriptor.yaml for what is replaced.
*/ -}}
{{- define "openstack.blueprintDescriptor" -}}
{{- $contract := deepCopy .Values.blueprintContract -}}
{{- $_ := set $contract "capabilities" (include "capabilities.set" . | fromJsonArray) -}}
{{- $placeholder := "^https://([^/]*[.])?example[.]com(/|$)" -}}
{{- $pe := .Values.publicEndpoints | default dict -}}
{{- $console := (.Values.console | default dict).url | default "" -}}
{{- $base := "" -}}
{{- if and $pe.enabled (has "horizon" (splitList " " (include "osh.selected" (list $)))) -}}
{{- $base = $pe.baseDomain | default "" -}}
{{- end -}}
{{- $link := $contract.sso.deepLink -}}
{{- $pre := $link.preRedirect | default dict -}}
{{- if or (eq ($pre.type | default "") "token-rescope") (regexMatch $placeholder ($pre.endpoint | default "")) -}}
{{- $_ := unset $link "preRedirect" -}}
{{- end -}}
{{- if regexMatch $placeholder $link.urlTemplate -}}
{{- if $console -}}
{{- $_ := set $link "urlTemplate" $console -}}
{{- else if $base -}}
{{- $_ := set $link "urlTemplate" (printf "https://horizon.%s/auth/switch/{project}/" $base) -}}
{{- else -}}
{{- $_ := unset $contract.sso "deepLink" -}}
{{- end -}}
{{- end -}}
{{- $out := $contract.sso.logout -}}
{{- if regexMatch $placeholder ($out.backchannelLogoutUrl | default "") -}}
{{- if $base -}}
{{- $_ := set $out "backchannelLogoutUrl" (printf "https://horizon.%s/auth/backchannel-logout/" $base) -}}
{{- else -}}
{{- $_ := unset $out "backchannelLogoutUrl" -}}
{{- end -}}
{{- end -}}
{{- $logoutUrl := ternary $out.sloUrl $out.backchannelLogoutUrl (eq ($out.mode | default "") "saml-slo") -}}
{{- if and $contract.sso.deepLink $logoutUrl -}}
{{- toJson $contract -}}
{{- end -}}
{{- end -}}
