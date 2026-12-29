{{- /*
The CEL of "settings the platform can limit" (templates/order-limits.yaml).

It is written from three trees:
  f  the fields of the umbrella's schema (files/order-fields.json): a map for an object with declared properties, else
     whether `""` and `[]` count as not set there;
  d  the defaults the API server fills in (files/order-defaults.json, generated from the umbrella's schema);
  a  the released fields (orderLimits.allowedFields): true for a released field, a map above one.

Every object of spec that a tree reaches into is a NODE: spec itself, and below it each object the schema declares
properties for, or that holds a released field. A node has two variables, its new and its old value ({} where it is
absent), and one condition that reads only the node's own keys. CEL has no recursion; this needs none, and the expression grows with the number of fields
and not with their depth.

An empty value counts as not set: `{}` for any field of a node the schema knows, `""` and `[]` where f says so. Absent
and empty pass for one another; any other value replaced by an empty one is a change. A node checks its own keys, so an
emptied object is refused when a key it held is not itself empty or the default.

An order is compared key by key and not as one whole spec: which objects the API server creates to hold defaults differs
between core-provider releases and between served versions of the CRD, and a value left out is never a value set. Every
value is type-checked before it is walked and every key tested before it is read, so a value of an unexpected shape is
refused with the policy's message and not with an evaluation error.
*/ -}}

{{- /* The released fields as a tree. A released field wins over a longer path below it, in either order. */ -}}
{{- define "orderLimits.tree" -}}
{{- $tree := dict -}}
{{- range $path := . -}}
{{- $node := $tree -}}
{{- $parts := splitList "." $path -}}
{{- range $i, $part := $parts -}}
{{- if eq $i (sub (len $parts) 1) -}}
{{- $_ := set $node $part true -}}
{{- else if not (hasKey $node $part) -}}
{{- $child := dict -}}
{{- $_ := set $node $part $child -}}
{{- $node = $child -}}
{{- else if kindIs "map" (get $node $part) -}}
{{- $node = get $node $part -}}
{{- else -}}
{{- break -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- toJson $tree -}}
{{- end -}}

{{- /* The nodes under (and including) the one at `path`, as a JSON array, a parent before its children. Each is
     {path, known, released (names), nodes (names), empty (names), leaves (name -> default)}. Arguments: path (list), f
     (absent below a field the schema declares no properties for), d, a. */ -}}
{{- define "orderLimits.nodes" -}}
{{- $released := list -}}
{{- $below := list -}}
{{- $leaves := dict -}}
{{- $empty := list -}}
{{- $found := list -}}
{{- $known := kindIs "map" .f -}}
{{- $fields := ternary .f dict $known -}}
{{- range $name := concat (keys $fields) (keys .d) (keys .a) | uniq | sortAlpha -}}
{{- $f := get $fields $name -}}
{{- $d := get $.d $name -}}
{{- $a := get $.a $name -}}
{{- if and (kindIs "map" $a) (hasKey $.d $name) (not (kindIs "map" $d)) -}}
{{- fail (printf "orderLimits.allowedFields reaches below spec.%s, which is one value and not an object: release the field itself." (join "." (append $.path $name))) -}}
{{- end -}}
{{- if and (hasKey $.a $name) (not (kindIs "map" $a)) -}}
{{- $released = append $released $name -}}
{{- else if or (hasKey $.a $name) (kindIs "map" $f) (kindIs "map" $d) -}}
{{- $below = append $below $name -}}
{{- $sub := dict "path" (append $.path $name) "f" $f "d" (ternary $d dict (kindIs "map" $d)) "a" ($a | default dict) -}}
{{- $found = concat $found (include "orderLimits.nodes" $sub | fromJsonArray) -}}
{{- else -}}
{{- if hasKey $.d $name -}}
{{- $_ := set $leaves $name $d -}}
{{- end -}}
{{- if and (kindIs "bool" $f) $f -}}
{{- $empty = append $empty $name -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $node := dict "path" .path "known" $known "released" $released "nodes" $below "empty" $empty "leaves" $leaves -}}
{{- prepend $found $node | toJson -}}
{{- end -}}

{{- /* A CEL list of names, as ['a', 'b']. The names are of the schema's and of allowedFields' pattern: no quote. */ -}}
{{- define "orderLimits.names" -}}
{{- $quoted := list -}}
{{- range . -}}
{{- $quoted = append $quoted (printf "'%s'" .) -}}
{{- end -}}
{{- printf "[%s]" (join ", " $quoted) -}}
{{- end -}}

{{- /* "Between the old and the new value of this node only released fields changed, apart from what its child nodes
     check". A key that one side lacks passes when the other holds its default: the two say the same. On CREATE every
     old value is {}, so this reads "only released fields, defaults and empty values are set". Arguments: node, new, old
     (names of variables). */ -}}
{{- define "orderLimits.condition" -}}
{{- $x := printf "variables.%s" .new -}}
{{- $o := printf "variables.%s" .old -}}
{{- $always := list -}}
{{- with concat .node.released .node.nodes -}}
{{- $always = append $always (printf "k in %s" (include "orderLimits.names" .)) -}}
{{- end -}}
{{- $new := concat (list (printf "(k in %s && %s[k] == %s[k])" $o $x $o)) $always -}}
{{- $gone := concat (list (printf "k in %s" $x)) $always -}}
{{- if .node.known -}}
{{- $newEmpty := printf "%s[k] == {}" $x -}}
{{- $oldEmpty := printf "%s[k] == {}" $o -}}
{{- with .node.empty -}}
{{- $names := include "orderLimits.names" . -}}
{{- $newEmpty = printf "%s || k in %s && (%s[k] == \"\" || %s[k] == [])" $newEmpty $names $x $x -}}
{{- $oldEmpty = printf "%s || k in %s && (%s[k] == \"\" || %s[k] == [])" $oldEmpty $names $o $o -}}
{{- end -}}
{{- $new = append $new (printf "(!(k in %s) && (%s))" $o $newEmpty) -}}
{{- $gone = append $gone (printf "(%s)" $oldEmpty) -}}
{{- end -}}
{{- range $name, $default := .node.leaves -}}
{{- $new = append $new (printf "(k == '%s' && !(k in %s) && %s[k] == %s)" $name $o $x (toJson $default)) -}}
{{- $gone = append $gone (printf "(k == '%s' && %s[k] == %s)" $name $o (toJson $default)) -}}
{{- end -}}
{{- printf "(%s == %s || (type(%s) == map && type(%s) == map && %s.all(k, %s) && %s.all(k, %s)))" $x $o $x $o $x (join " || " $new) $o (join " || " $gone) -}}
{{- end -}}

{{- /* {variables: [{name, expression}], condition} for the released fields `allowed`, the fields and the defaults. */ -}}
{{- define "orderLimits.cel" -}}
{{- $released := include "orderLimits.tree" .allowed | fromJson -}}
{{- $nodes := include "orderLimits.nodes" (dict "path" list "f" .fields "d" .defaults "a" $released) | fromJsonArray -}}
{{- $variables := list (dict "name" "new0" "expression" "has(object.spec) ? object.spec : dyn({})") (dict "name" "old0" "expression" "oldObject != null && has(oldObject.spec) ? oldObject.spec : dyn({})") -}}
{{- $conditions := list -}}
{{- $index := dict -}}
{{- range $i, $node := $nodes -}}
{{- $_ := set $index (join "." $node.path) $i -}}
{{- if $node.path -}}
{{- $parent := get $index (join "." (initial $node.path)) | int -}}
{{- $name := last $node.path -}}
{{- range $side := list "new" "old" -}}
{{- $from := printf "variables.%s%d" $side $parent -}}
{{- $variables = append $variables (dict "name" (printf "%s%d" $side $i) "expression" (printf "type(%s) == map && '%s' in %s ? %s['%s'] : dyn({})" $from $name $from $from $name)) -}}
{{- end -}}
{{- end -}}
{{- $conditions = append $conditions (include "orderLimits.condition" (dict "node" $node "new" (printf "new%d" $i) "old" (printf "old%d" $i))) -}}
{{- end -}}
{{- dict "variables" $variables "condition" (join " && " $conditions) | toJson -}}
{{- end -}}
