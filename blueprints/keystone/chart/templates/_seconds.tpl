{{/* keystone.seconds (list <value>): a whole number of seconds, 0 or more, as digits, or "" for anything else. */}}
{{- define "keystone.seconds" -}}
{{- $v := index . 0 -}}
{{- $s := "" -}}
{{- if or (kindIs "float64" $v) (kindIs "float32" $v) -}}
{{- $s = regexReplaceAll "[.]0+$" (printf "%f" $v) "" -}}
{{- else if or (kindIs "string" $v) (kindIs "int64" $v) (kindIs "int" $v) (kindIs "uint64" $v) -}}
{{- $s = toString $v -}}
{{- end -}}
{{- if regexMatch "^(0|[1-9][0-9]{0,9})$" $s -}}{{- $s -}}{{- end -}}
{{- end -}}
