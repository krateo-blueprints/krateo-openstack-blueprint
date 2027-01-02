{{/*
Krateo blueprint addition: what the two TLS switches of a chart need from the order, said in one place. Without it a missing
issuer or port stops the render with an index error that names neither, and a switch that protects nothing looks like one that does.

  {{- dict "envAll" . "service" "glance" "conf" "glance" | include "helm-toolkit.utils.require_tls_values" }}

service  the key under secrets.tls.client whose certificate the chart requests
conf     the key under conf that holds the service's oslo.messaging options; leave it out for a service that sends no messages

Call it in templates/validate.yaml: Helm renders templates in reverse order of their names, so it speaks before the others.
Renders nothing.
*/}}
{{- define "helm-toolkit.utils.require_tls_values" -}}
{{- $envAll := .envAll -}}{{- $service := .service -}}{{- $conf := .conf | default "" -}}
{{- $tls := $envAll.Values.tls | default dict -}}
{{- $client := index ((($envAll.Values.secrets).tls).client | default dict) $service -}}
{{- if and (or $tls.oslo_db $tls.oslo_messaging) $client }}
{{- $override := ((($envAll.Values.endpoints).oslo_db).host_fqdn_override).default -}}
{{- $issuer := "" -}}
{{- if kindIs "map" $override }}{{- $issuer = (($override.tls).issuerRef).name -}}{{- end }}
{{- if not $issuer }}
{{- fail (printf "%s: tls.oslo_db and tls.oslo_messaging need a client certificate from cert-manager: set endpoints.oslo_db.host_fqdn_override.default.tls.issuerRef.name and .kind to your Issuer or ClusterIssuer (also when only tls.oslo_messaging is on)." $service) }}
{{- end }}
{{- end }}
{{- if $tls.oslo_messaging }}
{{- if not $conf }}
{{- fail (printf "%s: tls.oslo_messaging is not supported here: this service sends no messages, or its chart cannot give its programs a certificate for RabbitMQ. Remove it." $service) }}
{{- end }}
{{- $https := ((($envAll.Values.endpoints).oslo_messaging).port).https | default dict -}}
{{- if and ($envAll.Values.manifests | default dict).secret_rabbitmq (not (or $https.internal $https.default)) }}
{{- fail (printf "%s: tls.oslo_messaging needs the port of RabbitMQ's management API with TLS: set endpoints.oslo_messaging.port.https.default (RabbitMQ's own default is 15671)." $service) }}
{{- end }}
{{- $rabbit := (index ($envAll.Values.conf | default dict) $conf | default dict).oslo_messaging_rabbit | default dict -}}
{{- if ne ($rabbit.ssl | default false | toString | lower) "true" }}
{{- fail (printf "%s: tls.oslo_messaging alone mounts a certificate and leaves the messages themselves unencrypted. Set conf.%s.oslo_messaging_rabbit.ssl to true with ssl_ca_file, ssl_cert_file and ssl_key_file (ca.crt, tls.crt and tls.key in /etc/rabbitmq/certs) and endpoints.oslo_messaging.port.amqp.default to the broker's TLS port, or remove tls.oslo_messaging." $service $conf) }}
{{- end }}
{{- end }}
{{- end -}}
