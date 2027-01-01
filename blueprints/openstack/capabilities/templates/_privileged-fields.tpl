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

A closed part (openstackClosedFields) is read the other way round: everything in it belongs to the platform except the
fields it lists, so a field added to the schema later is the platform's until somebody lists it. The new and the old
part must be equal once the listed fields are left out, in both directions: a field removed is a field changed, since
the rest of the part is what the platform set. A field that is absent counts as the default its schema fills in, and as
{} where there is none, so what the API server fills in beside a listed field passes.
A part whose schema takes null (privilegedFields.nullIsEmpty) reads null as {} on both sides: the charts take it as empty,
so null there sets nothing. null in place of a part that holds a field of the platform still removes it, and is refused.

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

{{- /* The new and the old value of a closed part, equal outside its open fields. Arguments: x, o (CEL of the new and old
     value), open (list of dotted paths below it that anybody may set), d (the defaults below it), depth. A level is
     walked key by key where an open field or a default lies further down; every other key is compared whole. */ -}}
{{- define "privilegedFields.closed" -}}
{{- $x := .x -}}
{{- $o := .o -}}
{{- $depth := int .depth -}}
{{- $k := printf "k%d" $depth -}}
{{- $n := printf "n%d" $depth -}}
{{- $p := printf "p%d" $depth -}}
{{- $leaves := list -}}
{{- $below := dict -}}
{{- $filled := dict -}}
{{- range .open -}}
{{- if not (contains "." .) -}}
{{- $leaves = append $leaves . -}}
{{- end -}}
{{- end -}}
{{- range .open -}}
{{- $parts := splitList "." . -}}
{{- if and (gt (len $parts) 1) (not (has (first $parts) $leaves)) -}}
{{- $key := first $parts -}}
{{- $_ := set $below $key (append (get $below $key | default list) (join "." (rest $parts))) -}}
{{- end -}}
{{- end -}}
{{- range $key, $value := .d -}}
{{- if has $key $leaves -}}
{{- else if kindIs "map" $value -}}
{{- if not (hasKey $below $key) -}}
{{- $_ := set $below $key list -}}
{{- end -}}
{{- else -}}
{{- $_ := set $filled $key (toJson $value) -}}
{{- end -}}
{{- end -}}
{{- $known := list -}}
{{- range (concat $leaves (keys $below) (keys $filled) | uniq | sortAlpha) -}}
{{- $known = append $known (printf "'%s'" .) -}}
{{- end -}}
{{- $terms := list (printf "type(%s) == map" $x) (printf "type(%s) == map" $o) -}}
{{- $terms = append $terms (printf "%s.all(%s, %s in [%s] || %s[%s] == (%s in %s ? %s[%s] : dyn({})))" $x $k $k (join ", " $known) $x $k $k $o $o $k) -}}
{{- $terms = append $terms (printf "%s.all(%s, %s in [%s] || %s in %s || %s[%s] == {})" $o $k $k (join ", " $known) $k $x $o $k) -}}
{{- range $key, $value := $filled -}}
{{- $terms = append $terms (printf "('%s' in %s ? %s['%s'] : dyn(%s)) == ('%s' in %s ? %s['%s'] : dyn(%s))" $key $x $x $key $value $key $o $o $key $value) -}}
{{- end -}}
{{- $d := .d -}}
{{- range $key, $open := $below -}}
{{- $sub := get $d $key -}}
{{- $inner := include "privilegedFields.closed" (dict "x" $n "o" $p "open" $open "d" (ternary $sub dict (kindIs "map" $sub)) "depth" (add1 $depth)) -}}
{{- $terms = append $terms (printf "['%s' in %s ? %s['%s'] : dyn({})].all(%s, ['%s' in %s ? %s['%s'] : dyn({})].all(%s, %s))" $key $x $x $key $n $key $o $o $key $p $inner) -}}
{{- end -}}
{{- printf "(%s == %s || (%s))" $x $o (join " && " $terms) -}}
{{- end -}}

{{- /* The closed parts whose null is an empty part, as JSON: the ones the umbrella's schema lets be null, and whose fields
     the charts read as unset then. Not blueprintContract: Helm deletes the chart's contract with null.
     hack/validate-privileged-fields.py holds this equal to the schema. */ -}}
{{- define "privilegedFields.nullIsEmpty" -}}
["console"]
{{- end -}}

{{- /* [{path, expression}] for the component fields and the Openstack fields. Arguments: component, openstack (lists of
     dotted paths), defaults (the Openstack schema's defaults), open (componentOpenKeys: path -> key names), off
     (componentOffSwitches), closed (openstackClosedFields: a field directly under spec -> the dotted paths below it that
     stay open). */ -}}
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
{{- $out = append $out (dict "path" $path "scope" "openstack" "expression" (printf "!variables.isOpenstack || %s" $top)) -}}
{{- end -}}
{{- range $field, $open := (.closed | default dict) -}}
{{- $sub := get $.defaults $field -}}
{{- $whole := include "privilegedFields.closed" (dict "x" "n0" "o" "p0" "open" ($open | default list) "d" (ternary $sub dict (kindIs "map" $sub)) "depth" 1) -}}
{{- $sides := list -}}
{{- range $s := list "variables.newSpec" "variables.oldSpec" -}}
{{- $set := printf "type(%s) == map && '%s' in %s" $s $field $s -}}
{{- if has $field (include "privilegedFields.nullIsEmpty" $ | fromJsonArray) -}}
{{- $set = printf "%s && %s['%s'] != null" $set $s $field -}}
{{- end -}}
{{- $sides = append $sides (printf "[%s ? %s['%s'] : dyn({})]" $set $s $field) -}}
{{- end -}}
{{- $out = append $out (dict "path" $field "scope" "closed" "open" ($open | default list) "expression" (printf "!variables.isOpenstack || %s.all(n0, %s.all(p0, %s))" (first $sides) (last $sides) $whole)) -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}
