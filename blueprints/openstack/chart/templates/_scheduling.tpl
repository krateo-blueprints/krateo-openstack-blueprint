{{- /* scheduling.controlPlaneNodeLabel: the node label the control-plane pods are scheduled on. Clusters whose node labels
       cannot be changed (generated nodes carrying only the standard kubernetes.io/* labels) cannot carry the charts'
       default openstack-control-plane=enabled, so the label is a value.

       files/control-plane-roles.yaml (hack/gen-control-plane-roles.py, generated from the component charts) lists, per
       component, the `labels.<role>` paths whose chart default is that default label. The setting replaces exactly those:
       the compute, openvswitch and network-node roles are not in the file and are never touched. The SAME value feeds
       the node-label precondition (osh.nodeLabelTable), so what is checked and what the pods select cannot disagree.
       hack/validate-control-plane-label.py checks all of it. */ -}}

{{- /* The generated roles file, as a dict {label: {key, value}, roles: {<component>: [<path>...]}}. */ -}}
{{- define "osh.controlPlaneRoles" -}}
{{- .Files.Get "files/control-plane-roles.yaml" | fromYaml | toJson -}}
{{- end -}}

{{- /* The effective control-plane label, as JSON {key, value, custom}. custom is false when it is the charts' default, and
       then nothing below changes anything. */ -}}
{{- define "osh.controlPlaneLabel" -}}
{{- $roles := include "osh.controlPlaneRoles" . | fromJson -}}
{{- $set := (($.Values.scheduling | default dict).controlPlaneNodeLabel) | default dict -}}
{{- $key := $set.key | default $roles.label.key | toString -}}
{{- $value := $set.value | default $roles.label.value | toString -}}
{{- dict "key" $key "value" $value "custom" (not (and (eq $key $roles.label.key) (eq $value $roles.label.value))) | toJson -}}
{{- end -}}

{{- /* The role paths of component $name that componentValues leaves alone, i.e. that follow the setting. A role whose
       node_selector_key or node_selector_value componentValues.<name>.labels.<path> sets is the operator's own and is not. */ -}}
{{- define "osh.controlPlaneFollowingRoles" -}}
{{- $top := index . 0 -}}{{- $name := index . 1 -}}
{{- $roles := include "osh.controlPlaneRoles" $top | fromJson -}}
{{- $ov := (index ($top.Values.componentValues | default dict) $name) | default dict -}}
{{- $out := list -}}
{{- range $path := (index $roles.roles $name | default list) -}}
{{- $cur := ($ov.labels | default dict) -}}
{{- range $p := splitList "." $path -}}{{- $cur = (index ($cur | default dict) $p) -}}{{- end -}}
{{- $cur = $cur | default dict -}}
{{- if not (or (hasKey $cur "node_selector_key") (hasKey $cur "node_selector_value")) -}}{{- $out = append $out $path -}}{{- end -}}
{{- end -}}
{{- $out | toJson -}}
{{- end -}}

{{- /* What the setting changes in component $name's values, as JSON; empty at the default, and then compositions.yaml merges
       nothing, so the component's spec is exactly what it was. */ -}}
{{- define "osh.controlPlaneValues" -}}
{{- $top := index . 0 -}}{{- $name := index . 1 -}}
{{- $label := include "osh.controlPlaneLabel" $top | fromJson -}}
{{- if $label.custom -}}
{{- $labels := dict -}}
{{- range $path := (include "osh.controlPlaneRoles" $top | fromJson).roles | default dict | dig $name list -}}
{{- $leaf := dict "node_selector_key" $label.key "node_selector_value" $label.value -}}
{{- range $p := (reverse (splitList "." $path)) -}}{{- $leaf = dict $p $leaf -}}{{- end -}}
{{- $labels = mergeOverwrite $labels $leaf -}}
{{- end -}}
{{- if $labels -}}{{- dict "labels" $labels | toJson -}}{{- end -}}
{{- end -}}
{{- end -}}

{{- /* The node-label precondition table of the SELECTED components, as a JSON list of {key, value, components}: the values
       table .Values.nodeLabelPreconditions, with the default control-plane entry carrying the effective label, and, in it,
       only the components that have at least one role componentValues does not set. A component whose every control-plane
       role is set by componentValues no longer selects on the setting, so requiring it would refuse a cluster over a label
       none of its pods asks for; the label componentValues sets is the operator's own and is not checked (as before).
       At the default and with no such override this is the values table unchanged. */ -}}
{{- define "osh.nodeLabelTable" -}}
{{- $top := . -}}
{{- $roles := include "osh.controlPlaneRoles" $top | fromJson -}}
{{- $label := include "osh.controlPlaneLabel" $top | fromJson -}}
{{- $out := list -}}
{{- range $p := ($top.Values.nodeLabelPreconditions | default list) -}}
{{- if and (eq ($p.key | toString) $roles.label.key) (eq ($p.value | toString) $roles.label.value) -}}
{{- $comps := list -}}
{{- range $c := ($p.components | default list) -}}
{{- if or (not (hasKey $roles.roles $c)) (gt (len (include "osh.controlPlaneFollowingRoles" (list $top $c) | fromJsonArray)) 0) -}}{{- $comps = append $comps $c -}}{{- end -}}
{{- end -}}
{{- $out = append $out (dict "key" $label.key "value" $label.value "components" $comps) -}}
{{- else -}}
{{- $out = append $out (dict "key" ($p.key | toString) "value" ($p.value | toString) "components" ($p.components | default list)) -}}
{{- end -}}
{{- end -}}
{{- $out | toJson -}}
{{- end -}}
