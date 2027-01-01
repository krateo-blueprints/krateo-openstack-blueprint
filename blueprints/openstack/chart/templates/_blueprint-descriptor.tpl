{{- /*
The published blueprintContract as JSON, or nothing when this installation has no address for the console.

The descriptor is published whole or not at all: contract v2 requires every section, sso.deepLink and the address of the
logout mode (backchannelLogoutUrl, or sloUrl with saml-slo). See templates/blueprint-descriptor.yaml for what is replaced.
The schema does not ask for the sections, so that an order may set one alone; a section emptied by the values (null
deletes the chart's own) is caught here.
*/ -}}
{{- define "openstack.blueprintDescriptor" -}}
{{- $contract := deepCopy (.Values.blueprintContract | default dict) -}}
{{- $_ := set $contract "capabilities" (include "capabilities.set" . | fromJsonArray) -}}
{{- $whole := true -}}
{{- range (list "version" "blueprint" "identity" "roleMapping" "capabilities" "sso" "usage" "health" "tagging" "ticketing") -}}
{{- if not (get $contract .) -}}
{{- $whole = false -}}
{{- end -}}
{{- end -}}
{{- /* The schema lets an order set the ticket's category alone, so the queue can be emptied too. */ -}}
{{- if not (($contract.ticketing | default dict).routing | default dict).queue -}}
{{- $whole = false -}}
{{- end -}}
{{- if $whole -}}
{{- $placeholder := include "openstack.addressPlaceholder" . -}}
{{- $pe := .Values.publicEndpoints | default dict -}}
{{- $console := (.Values.console | default dict).url | default "" -}}
{{- $horizonUrl := (.Values.console | default dict).horizonUrl | default "" -}}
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
{{- $_ := unset $out "backchannelLogoutUrl" -}}
{{- if not (include "openstack.logoutAddressUnused" .) -}}
{{- if $horizonUrl -}}
{{- $_ := set $out "backchannelLogoutUrl" (printf "%s/auth/backchannel-logout/" (trimSuffix "/" $horizonUrl)) -}}
{{- else if $base -}}
{{- $_ := set $out "backchannelLogoutUrl" (printf "https://horizon.%s/auth/backchannel-logout/" $base) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* Whatever an address comes from (console.url, a baseDomain, the contract's sloUrl), a placeholder is no address. */ -}}
{{- if regexMatch $placeholder ($out.sloUrl | default "") -}}
{{- $_ := unset $out "sloUrl" -}}
{{- end -}}
{{- if regexMatch $placeholder (($contract.sso.deepLink | default dict).urlTemplate | default "") -}}
{{- $_ := unset $contract.sso "deepLink" -}}
{{- end -}}
{{- $logoutUrl := ternary $out.sloUrl $out.backchannelLogoutUrl (eq ($out.mode | default "") "saml-slo") -}}
{{- if and $contract.sso.deepLink $logoutUrl -}}
{{- toJson $contract -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* An address that stands for "not set": a host under example.com, in any case of letters. */ -}}
{{- define "openstack.addressPlaceholder" -}}
(?i)^https://([^/]*[.])?example[.]com([/:?#]|$)
{{- end -}}

{{- /*
Why the setting that would give the logout address (console.horizonUrl, else publicEndpoints) gives none, as a sentence;
nothing when it gives one or when neither is set. The same for every logout mode. The address is
published only where something answers: the horizon chart serves /auth/backchannel-logout/ when
conf.horizon.backchannel_logout.enabled is true, which is off in that chart, so what the order sets for Horizon decides.
*/ -}}
{{- define "openstack.logoutAddressUnused" -}}
{{- $placeholder := include "openstack.addressPlaceholder" . -}}
{{- $url := (.Values.console | default dict).horizonUrl | default "" -}}
{{- $pe := .Values.publicEndpoints | default dict -}}
{{- $from := "" -}}
{{- if $url -}}
{{- $from = "console.horizonUrl" -}}
{{- else if and $pe.enabled $pe.baseDomain -}}
{{- $from = "publicEndpoints" -}}
{{- $url = printf "https://horizon.%s" $pe.baseDomain -}}
{{- end -}}
{{- if $from -}}
{{- $node := .Values.componentValues -}}
{{- range (list "horizon" "conf" "horizon" "backchannel_logout" "enabled") -}}
{{- if kindIs "map" $node -}}
{{- $node = get $node . -}}
{{- else -}}
{{- $node = "" -}}
{{- end -}}
{{- end -}}
{{- $why := "" -}}
{{- if regexMatch $placeholder $url -}}
{{- $why = "its host is under example.com, a placeholder" -}}
{{- else if not (has "horizon" (splitList " " (include "osh.selected" (list $)))) -}}
{{- $why = "Horizon is not among the components" -}}
{{- else if ne (toString $node) "true" -}}
{{- $why = "Horizon's sign-out receiver is off (componentValues.horizon.conf.horizon.backchannel_logout.enabled: true turns it on)" -}}
{{- end -}}
{{- if $why -}}
{{- printf "%s gives no logout address, because %s" $from $why -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /*
Why no descriptor is published, as a sentence; nothing when one is. NOTES.txt shows it, and the ConfigMap
<release>-descriptor-not-published (blueprint-descriptor.yaml) holds it, since core-provider shows no NOTES.txt.
*/ -}}
{{- define "openstack.descriptorMissing" -}}
{{- if not (include "openstack.blueprintDescriptor" .) -}}
{{- $placeholder := include "openstack.addressPlaceholder" . -}}
{{- $sso := (.Values.blueprintContract | default dict).sso | default dict -}}
{{- $out := $sso.logout | default dict -}}
{{- $unused := "" -}}
{{- if and (regexMatch $placeholder (($sso.deepLink | default dict).urlTemplate | default "")) (regexMatch $placeholder ((.Values.console | default dict).url | default "")) -}}
{{- $unused = "console.url gives no console address, because its host is under example.com, a placeholder" -}}
{{- else if and (eq ($out.mode | default "") "saml-slo") (regexMatch $placeholder ($out.sloUrl | default "")) -}}
{{- $unused = "blueprintContract.sso.logout.sloUrl gives no logout address, because its host is under example.com, a placeholder" -}}
{{- else if and (ne ($out.mode | default "") "saml-slo") (regexMatch $placeholder ($out.backchannelLogoutUrl | default "")) -}}
{{- $unused = include "openstack.logoutAddressUnused" . -}}
{{- end -}}
{{- if $unused -}}
{{- printf "No blueprint descriptor is published: %s." $unused -}}
{{- else -}}
No blueprint descriptor is published: set console.url and console.horizonUrl (with Horizon's sign-out receiver on) or blueprintContract.sso.logout.backchannelLogoutUrl (sloUrl with mode saml-slo), or enable publicEndpoints with a baseDomain, Horizon among the components and its sign-out receiver on, and leave no section of blueprintContract and no ticketing.routing.queue empty. A host under example.com counts as not set.
{{- end -}}
{{- end -}}
{{- end -}}
