#!/bin/bash

set -ex

{{/* Not run through tpl: the name and the further commands are values of the order. The name goes in as base64, so no
     character of it can leave its place. */}}
pool="$(printf %s '{{ required "conf.blazar.nova.aggregate_freepool_name is empty" .Values.conf.blazar.nova.aggregate_freepool_name | toString | b64enc }}' | base64 -d)"
# Nova refuses a second aggregate of one name, so a create after a failed lookup cannot duplicate: the Job retries.
openstack aggregate show "${pool}" >/dev/null 2>&1 || openstack aggregate create "${pool}" >/dev/null
{{- with .Values.bootstrap.script }}
{{ . }}
{{- end }}
