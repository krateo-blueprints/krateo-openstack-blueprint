{{- /*
The CEL of "fields that only the platform may set" (templates/privileged-fields.yaml).

One validation per listed path. It reads "between the old and the new object this path did not gain or change a value".
Written without recursion: every level of a path is one step, and a step binds the new and the old value at that level
with a one-element list, `[value].all(n, ...)`, so each level is written once whatever the depth. "*" walks every key of
the map at that level; a literal key that the new value lacks passes, since nothing is set there.

At every level the path needs a map. A value of another shape there (null, a list, a string, a number) is refused
unless it equals the old value, at every depth, spec included; {} is a map and passes. One exception: a value a "*"
reached, which the path names by no key, passes when it is not a map and not null, "" or [], since no key can be under
it and the charts keep such values beside the maps a "*" walks (endpoints.cluster_domain_suffix beside
endpoints.<service>, the list network.backend beside network.<service>). A chart reading a named key of a list or a
string fails its render.

At the end of a path, the new value passes when it
  - equals the old value;
  - is {}: Helm merges it with the chart's default, which stays. null, "" and [] count as set: Helm deletes or
    replaces the default with them;
  - is one of `passes` (the default the schema fills in, for the fields of an Openstack object);
  - is a map whose every key holds the old value of that key: a key removed is not a key set;
  - for a path with `open` keys (componentOpenKeys), is a map whose every key holds its old value or is one of `open`
    with an integer value;
  - for a path of switches (componentOffSwitches), is a map whose every key holds its old value or false.
On CREATE the old object is {} throughout.

A field of openstackKeepFields also has to stay when the old object holds it: its absence is not a safe default.

Every value is type-checked before it is walked and every key tested before it is read, so a value of an unexpected
shape is refused with the policy's message and not with an evaluation error.
*/ -}}

{{- /* Arguments: x, o (CEL of the new and old value), parts (path segments still to walk), depth (int, names the
     bound variables), passes (list of values, JSON-encoded), open (list of key names, JSON-encoded), star (whether x
     is a value a "*" reached). */ -}}
{{- define "privilegedFields.unchanged" -}}
{{- $x := .x -}}
{{- $o := .o -}}
{{- $k := printf "k%d" (int .depth) -}}
{{- if not .parts -}}
{{- $terms := list (printf "%s == %s" $x $o) (printf "%s == {}" $x) -}}
{{- range .passes -}}
{{- $terms = append $terms (printf "%s == %s" $x .) -}}
{{- end -}}
{{- if .off -}}
{{- $terms = append $terms (printf "(type(%s) == map && %s.all(%s, (type(%s) == map && %s in %s && %s[%s] == %s[%s]) || %s[%s] == false))" $x $x $k $o $k $o $x $k $o $k $x $k) -}}
{{- else if .open -}}
{{- $terms = append $terms (printf "(type(%s) == map && %s.all(%s, (type(%s) == map && %s in %s && %s[%s] == %s[%s]) || (%s in [%s] && type(%s[%s]) == int)))" $x $x $k $o $k $o $x $k $o $k $k (join ", " .open) $x $k) -}}
{{- else -}}
{{- $terms = append $terms (printf "(type(%s) == map && type(%s) == map && %s.all(%s, %s in %s && %s[%s] == %s[%s]))" $x $o $x $k $k $o $x $k $o $k) -}}
{{- end -}}
{{- printf "(%s)" (join " || " $terms) -}}
{{- else -}}
{{- $part := first .parts -}}
{{- $n := printf "n%d" (int .depth) -}}
{{- $p := printf "p%d" (int .depth) -}}
{{- $inner := include "privilegedFields.unchanged" (dict "x" $n "o" $p "parts" (rest .parts) "depth" (add1 .depth) "passes" .passes "open" .open "off" .off "star" (eq $part "*")) -}}
{{- $other := printf "%s == %s" $x $o -}}
{{- if .star -}}
{{- $other = printf "%s == %s || !(%s == null || %s == '' || %s == [])" $x $o $x $x $x -}}
{{- end -}}
{{- if eq $part "*" -}}
{{- printf "(type(%s) == map ? %s.all(%s, [%s[%s]].all(%s, [type(%s) == map && %s in %s ? %s[%s] : dyn({})].all(%s, %s))) : (%s))" $x $x $k $x $k $n $o $k $o $o $k $p $inner $other -}}
{{- else -}}
{{- printf "(type(%s) == map ? (!('%s' in %s) || [%s['%s']].all(%s, [type(%s) == map && '%s' in %s ? %s['%s'] : dyn({})].all(%s, %s))) : (%s))" $x $part $x $x $part $n $o $part $o $o $part $p $inner $other -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* The value at `path` (list) in the defaults tree `d`, as {found, value}. */ -}}
{{- define "privilegedFields.default" -}}
{{- $node := .d -}}
{{- $found := true -}}
{{- range .path -}}
{{- if and $found (kindIs "map" $node) (hasKey $node .) -}}
{{- $node = get $node . -}}
{{- else -}}
{{- $found = false -}}
{{- end -}}
{{- end -}}
{{- dict "found" $found "value" $node | toJson -}}
{{- end -}}

{{- /* [{path, expression}] for the component fields and the Openstack fields. Arguments: component, openstack (lists of
     dotted paths), defaults (the Openstack schema's defaults), open (componentOpenKeys: path -> key names), off
     (componentOffSwitches), keep (openstackKeepFields). */ -}}
{{- define "privilegedFields.cel" -}}
{{- $out := list -}}
{{- range $path := .component -}}
{{- $parts := splitList "." $path -}}
{{- $open := list -}}
{{- range (get ($.open | default dict) $path | default list) -}}
{{- $open = append $open (toJson (toString .)) -}}
{{- end -}}
{{- $off := has $path ($.off | default list) -}}
{{- $spec := include "privilegedFields.unchanged" (dict "x" "variables.newSpec" "o" "variables.oldSpec" "parts" $parts "depth" 0 "passes" list "open" $open "off" $off "star" false) -}}
{{- $cv := include "privilegedFields.unchanged" (dict "x" "variables.newSpec" "o" "variables.oldSpec" "parts" (concat (list "componentValues" "*") $parts) "depth" 0 "passes" list "open" $open "off" $off "star" false) -}}
{{- $out = append $out (dict "path" $path "scope" "component" "expression" (printf "variables.isOpenstack ? %s : %s" $cv $spec)) -}}
{{- end -}}
{{- range $path := .openstack -}}
{{- $parts := splitList "." $path -}}
{{- $d := include "privilegedFields.default" (dict "d" $.defaults "path" $parts) | fromJson -}}
{{- $passes := list -}}
{{- if and $d.found (not (kindIs "invalid" $d.value)) -}}
{{- $passes = list (toJson $d.value) -}}
{{- end -}}
{{- $top := include "privilegedFields.unchanged" (dict "x" "variables.newSpec" "o" "variables.oldSpec" "parts" $parts "depth" 0 "passes" $passes "open" list "off" false "star" false) -}}
{{- if has $path ($.keep | default list) -}}
{{- /* A field that may not be removed either: when the old spec holds it, the new one holds the same value. */ -}}
{{- $top = printf "(%s && (!(type(variables.oldSpec) == map && '%s' in variables.oldSpec) || (type(variables.newSpec) == map && '%s' in variables.newSpec && variables.newSpec['%s'] == variables.oldSpec['%s'])))" $top $path $path $path $path -}}
{{- end -}}
{{- $out = append $out (dict "path" $path "scope" "openstack" "expression" (printf "!variables.isOpenstack || %s" $top)) -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}
