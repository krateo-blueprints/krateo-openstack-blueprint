{{/*
Krateo (#618): the broker's name, and the RabbitMQ 3.10 broker it replaces.

Releases up to 0.3.89 ran RabbitMQ 3.10 as StatefulSet <deployment>-rabbitmq behind Service rabbitmq. RabbitMQ cannot be
updated from 3.10 to 4.x in place (four versions lie between, and the queues have to be made anew at the end), so 4.x is
a new broker with a name (broker.name), a Service (endpoints.oslo_messaging.hosts.default) and a volume of its own:
  - it never opens the 3.10 volume, which stays as it was: setting the previous release again finds it;
  - no client of one release reaches the other's broker while the update is under way.
While the old StatefulSet runs, this chart renders only with broker.replaceExisting (the umbrella passes its
messaging.replaceBroker, and refuses first, before any other component moves).

rabbitmq.broker_live and rabbitmq.broker_legacy_live are the chart's only lookups of a StatefulSet, as JSON ({} when
absent); hack/validate-credentials.py, validate-messaging-operator.py and validate-messaging-replacement.py replace
these two expressions with stand-ins.
*/}}

{{- define "rabbitmq.broker_name" -}}
{{- $name := (.Values.broker | default dict).name -}}
{{- if not $name }}{{ fail "broker.name is required: the RabbitMQ StatefulSet's name" }}{{ end -}}
{{- if eq $name (include "rabbitmq.broker_legacy_name" .) }}{{ fail (printf "broker.name is %s, the name of the RabbitMQ 3.10 broker: 4.x would open its volume, which it cannot read. Use another name (#618)." $name) }}{{ end -}}
{{- $name -}}
{{- end -}}

{{- define "rabbitmq.broker_legacy_name" -}}{{ printf "%s-rabbitmq" .deployment_name }}{{- end -}}

{{- define "rabbitmq.broker_live" -}}
{{- lookup "apps/v1" "StatefulSet" .Release.Namespace (include "rabbitmq.broker_name" .) | toJson -}}
{{- end -}}

{{- define "rabbitmq.broker_legacy_live" -}}
{{- lookup "apps/v1" "StatefulSet" .Release.Namespace (include "rabbitmq.broker_legacy_name" .) | toJson -}}
{{- end -}}

{{/* The pod and Service selector's own label: application and component are the same on both brokers' pods, so without it
     the new Service would list the old pod too while both exist. */}}
{{- define "rabbitmq.broker_label" -}}
krateo.io/broker: {{ include "rabbitmq.broker_name" . | quote }}
{{- end -}}

{{/* Refuses while the 3.10 broker runs and nobody agreed. Renders nothing. */}}
{{- define "rabbitmq.require_replacement" -}}
{{- if not (.Values.broker | default dict).replaceExisting -}}
{{- if include "rabbitmq.broker_legacy_live" . | fromJson -}}
{{- fail (printf "\n\nThis chart runs RabbitMQ 4.x, and this namespace still runs RabbitMQ 3.10 (StatefulSet %s), which cannot be updated in place. The new broker starts empty and the old one goes away with the messages in it; its volume stays. Set broker.replaceExisting: true to agree (with the openstack chart: messaging.replaceBroker). #618.\n" (include "rabbitmq.broker_legacy_name" .)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
