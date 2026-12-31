{{/*
horizon.pybool: (list <setting> <value>) -> True or False, for a True/False setting of local_settings.

Taken: a YAML boolean; the text true or false in any case; a number, or a text that is one (0 is False, any other
True); the text None (False). Anything else is refused with the setting's name.
*/}}
{{- define "horizon.pybool" -}}
{{- $name := index . 0 -}}
{{- $v := index . 1 -}}
{{- $on := "" -}}
{{- if kindIs "bool" $v -}}
{{- $on = ternary "1" "0" $v -}}
{{- else if or (kindIs "int" $v) (kindIs "int64" $v) (kindIs "float64" $v) -}}
{{- $on = ternary "0" "1" (eq (float64 $v) 0.0) -}}
{{- else if kindIs "string" $v -}}
{{- $s := trim (toString $v) -}}
{{- if eq (lower $s) "true" -}}
{{- $on = "1" -}}
{{- else if or (eq (lower $s) "false") (eq $s "None") -}}
{{- $on = "0" -}}
{{- else if regexMatch "^[-+]?([0-9]+[.]?[0-9]*|[.][0-9]+)([eE][-+]?[0-9]+)?$" $s -}}
{{- $on = ternary "0" "1" (eq (float64 $s) 0.0) -}}
{{- end -}}
{{- end -}}
{{- if eq $on "1" -}}
True
{{- else if eq $on "0" -}}
False
{{- else -}}
{{- fail (printf "conf.horizon.local_settings.config.%s takes true or false (or the text True or False), not %s" $name (toJson $v)) -}}
{{- end -}}
{{- end -}}
