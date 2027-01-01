{{- /*
FIELDS THAT ONLY THE PLATFORM MAY SET, at render time.

ONE FILE, TWO COPIES: charts/helm-toolkit/templates/snippets/_platform_limits.tpl, which every component chart includes
(templates/platform-limits.yaml), and blueprints/openstack/chart/templates/_platform-limits.tpl, which the umbrella
includes for each componentValues entry. The same for _platform_limits_generated.tpl and _platform-limits-generated.tpl,
which hack/gen-privileged-fields.py writes. hack/validate-privileged-fields.py fails when two copies differ.

A component chart refuses to render when its values hold one of these, unless the platform allows it:
  - extraObjects, and the lists of extra containers, init containers, volumes and service ports of `lists`: any value set;
  - a hostPath volume anywhere under pod.mounts;
  - a switch of `flags` on: images.local_registry.active, volume.use_local_path.enabled,
    volume.use_local_path_for_single_pod_cluster.enabled;
  - an image in images.tags from a repository outside `registries` (generated: the repositories of the charts' default
    images, exactly);
  - a string of `singleLine` (generated: the fields the charts' manifests write as they are) that is not one line of
    plain text: a character of badChars, a YAML sign first ({ [ ] } , # & * ! | > % @ ` ' " "- " "? "), "-" or "?"
    alone, ":" last, ": ", ":<tab>", " #" or "<tab>#" in it;
  - a line break or another control character (C0, DEL, C1), U+2028, U+2029, U+FEFF, U+FFFE or U+FFFF in any string of the
    values outside the fields that hold text of many lines (`multiLine`, generated: the fields whose default does;
    `text`, fields meant for such text whose default is empty; and `textOpen`, fields anybody may set that a chart
    writes with toJson), and in any key; in those fields the same except
    tab, line feed and a carriage return followed by a line feed. Text fields are checked and quoted. A one-line value with a line break is
    refused;
  - values that toYaml returns nothing for;
  - a key of a map of `keyPatterns` that its pattern does not match (the keys are written as they are).
The umbrella sees only what an order sets, not a chart's defaults, so it refuses more, in each
spec.componentValues.<component>:
  - the above;
  - any value at all, null, "" and [] included ({} passes), of `orderSet`, of the fields the charts' scripts write
    as they are (`scriptFields`, generated) and of the fields of many lines of text (`multiLine`, generated), except
    the keys of `openKeys` set to an integer, the switches of `offSwitches` turned off, and the fields of
    `orderSetExcept`; and a value above such a field that is not a map (notMaps). `manifests` is not in orderSet: a
    switch is decided at admission only (offSwitches applies to a map of switches in orderSet);
and spec.ociRepo other than its default; and in the rest of the spec (foundSpec) a character of badChars in any value
or key, outside the fields of umbrellaMultiLine, and a string of umbrellaSingleLine that is not one line of plain text
(both generated from the umbrella's own templates and defaults).

The platform allows them in the ConfigMap <namespace>/<name> of `settings` below, which a values file cannot name:
  data.fields      the names the message gives in brackets, one per line;
  data.registries  more repositories, one per line.
It is read only when a field is refused. Absent, it allows nothing. Without a cluster (`helm template`) `lookup` returns
nothing, which also allows nothing. A read that is refused fails the render.

A repository entry ending in "/" allows every repository below it; any other entry allows that repository only.
Registries limit where an image comes from, not which image of an allowed repository is used.
*/ -}}

{{- define "helm-toolkit.platform_limits.data" -}}
{
  "settings": {"namespace": "krateo-system", "name": "openstack-platform-limits"},
  "lists": [
    "extraObjects",
    "conductor.initContainers",
    "conductor.extraContainers",
    "libvirt.extraContainers",
    "openvswitch.extraContainers",
    "memcached.extraContainers",
    "memcached.extraServicePorts",
    "pod.extraContainers.*",
    "pod.extraVolumes.*"
  ],
  "flags": [
    "images.local_registry.active",
    "volume.use_local_path.enabled",
    "volume.use_local_path_for_single_pod_cluster.enabled"
  ],
  "orderSet": [
    "pod.security_context",
    "pod.mounts",
    "pod.useHostNetwork",
    "pod.runtimeClassName",
    "pod.probes.*.*.*.params",
    "volume.use_local_path",
    "volume.use_local_path_for_single_pod_cluster",
    "endpoints.*.namespace",
    "network.*.service.annotations",
    "network.*.ingress.annotations",
    "bootstrap.script",
    "identity.openrc",
    "bootstrap.image.script",
    "bootstrap.wait_for_computes.scripts",
    "jobs.*.extra_command",
    "conf.poststart",
    "conf.init_modules.script",
    "conf.dynamic_options.script",
    "conf.vencrypt.cert_init_sh",
    "conf.keystone_api_uwsgi",
    "conf.hooks.scripts",
    "conductor.pxe.script",
    "conductor.pxe.init_script",
    "conductor.http.script",
    "conductor.http.init_script"
  ],
  "openKeys": {
    "pod.probes.*.*.*.params": [
      "initialDelaySeconds",
      "periodSeconds",
      "timeoutSeconds",
      "successThreshold",
      "failureThreshold",
      "terminationGracePeriodSeconds"
    ]
  },
  "offSwitches": [
    "manifests"
  ],
  "orderSetExcept": [
    "conf.software.apache2",
    "conf.wsgi_keystone"
  ],
  "text": [
    "conf.apache",
    "conf.mpm_event",
    "conf.nginx",
    "conf.pools",
    "conf.security",
    "conf.sso_callback_template",
    "conf.tftp_map_file",
    "conf.wsgi_aodh",
    "conf.wsgi_ceilometer",
    "conf.wsgi_cfn",
    "conf.wsgi_cinder",
    "conf.wsgi_heat",
    "conf.wsgi_keystone",
    "conf.wsgi_nova_api",
    "conf.wsgi_nova_metadata",
    "conf.wsgi_placement",
    "conf.wsgi_script",
    "conf.horizon.apache",
    "conf.horizon.security",
    "conf.horizon.local_settings.template",
    "conf.database.my",
    "conf.database.00_base",
    "conf.database.config_override",
    "conf.database.99_force",
    "conf.swift_store",
    "network.ssh.public_key"
  ],
  "textOpen": [
    "conf.horizon.local_settings.config.raw.*"
  ],
  "keyPatterns": {
    "conf.horizon.local_settings.config.raw": "^[A-Za-z_][A-Za-z0-9_]*(\\[(\"[A-Za-z0-9_.-]*\"|'[A-Za-z0-9_.-]*'|[0-9]+)\\])*$"
  },
  "ociRepo": "oci://ghcr.io/krateo-blueprints/charts"
}
{{- end -}}

{{- /* The value at dotted `path` in map `values`, or nil. */ -}}
{{- define "helm-toolkit.platform_limits.at" -}}
{{- $node := .values -}}
{{- range (splitList "." .path) -}}
{{- if kindIs "map" $node -}}
{{- $node = get $node . -}}
{{- else -}}
{{- $node = "" -}}
{{- end -}}
{{- end -}}
{{- toJson (dict "v" $node) -}}
{{- end -}}

{{- /* The places under `node` that hold a hostPath volume, as a JSON list of dotted paths below `path`. */ -}}
{{- define "helm-toolkit.platform_limits.hostPaths" -}}
{{- $out := list -}}
{{- if kindIs "map" .node -}}
{{- range $k, $v := .node -}}
{{- if and (eq $k "hostPath") $v -}}
{{- $out = append $out $.path -}}
{{- else -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.hostPaths" (dict "node" $v "path" (printf "%s.%s" $.path $k)) | fromJsonArray) -}}
{{- end -}}
{{- end -}}
{{- else if kindIs "slice" .node -}}
{{- range $i, $v := .node -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.hostPaths" (dict "node" $v "path" (printf "%s[%d]" $.path $i)) | fromJsonArray) -}}
{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* The repository of an image reference: no digest, no tag. */ -}}
{{- define "helm-toolkit.platform_limits.repository" -}}
{{- $ref := first (splitList "@" (toString .)) -}}
{{- $parts := splitList "/" $ref -}}
{{- $last := last $parts -}}
{{- if contains ":" $last -}}
{{- $last = first (splitList ":" $last) -}}
{{- end -}}
{{- join "/" (append (initial $parts) $last) -}}
{{- end -}}

{{- /* Whether repository `repo` is allowed by the entries `registries`: "true" or "". */ -}}
{{- define "helm-toolkit.platform_limits.allowedRepository" -}}
{{- $ok := false -}}
{{- range .registries -}}
{{- if or (eq $.repo .) (and (hasSuffix "/" .) (hasPrefix . $.repo)) -}}
{{- $ok = true -}}
{{- end -}}
{{- end -}}
{{- if $ok -}}true{{- end -}}
{{- end -}}

{{- /* [{path, v}] for the dotted pattern `parts` (list, "*" any one key or any item of a list) under `node`; `path` is
     the prefix. */ -}}
{{- define "helm-toolkit.platform_limits.matches" -}}
{{- $out := list -}}
{{- if not .parts -}}
{{- $out = append $out (dict "path" .path "v" .node) -}}
{{- else if kindIs "map" .node -}}
{{- $head := first .parts -}}
{{- $keys := list -}}
{{- if eq $head "*" -}}
{{- $keys = keys .node | sortAlpha -}}
{{- else if hasKey .node $head -}}
{{- $keys = list $head -}}
{{- end -}}
{{- range $k := $keys -}}
{{- $p := $k -}}
{{- if $.path -}}
{{- $p = printf "%s.%s" $.path $k -}}
{{- end -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.matches" (dict "node" (get $.node $k) "parts" (rest $.parts) "path" $p) | fromJsonArray) -}}
{{- end -}}
{{- else if and (kindIs "slice" .node) (eq (first .parts) "*") -}}
{{- range $i, $v := .node -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.matches" (dict "node" $v "parts" (rest $.parts) "path" (printf "%s[%d]" $.path $i)) | fromJsonArray) -}}
{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* Whether `v` counts as set: "true" or "". */ -}}
{{- define "helm-toolkit.platform_limits.isSet" -}}
{{- if kindIs "invalid" . -}}
{{- else if or (kindIs "map" .) (kindIs "slice" .) (kindIs "string" .) -}}
{{- if . -}}true{{- end -}}
{{- else -}}true{{- end -}}
{{- end -}}

{{- /* Whether string `s` holds a character a one-line value may not hold: "true" or "". With `text` false that is
     every control character (C0 with tab, line feed and carriage return, DEL, and C1 with U+0085), U+2028 and
     U+2029, which YAML also reads as line breaks, and U+FEFF, U+FFFE and U+FFFF; with `text` true (a field of many
     lines of text) the same except tab, line feed and a carriage return followed by a line feed.
     hack/privileged_fields_scan.py holds the same two expressions (BAD_CHARS_RE2, BAD_TEXT_CHARS_RE2);
     hack/validate-privileged-fields.py keeps them equal. */ -}}
{{- define "helm-toolkit.platform_limits.badChars" -}}
{{- if .text -}}
{{- if regexMatch "[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x{7f}-\\x{9f}\\x{2028}\\x{2029}\\x{feff}\\x{fffe}\\x{ffff}]|\\x0d([^\\x0a]|$)" .s -}}true{{- end -}}
{{- else -}}
{{- if regexMatch "[\\x00-\\x1f\\x{7f}-\\x{9f}\\x{2028}\\x{2029}\\x{feff}\\x{fffe}\\x{ffff}]" .s -}}true{{- end -}}
{{- end -}}
{{- end -}}

{{- /* Whether string `s` is one line of plain text, as a manifest may hold it unquoted: "true" or "". */ -}}
{{- define "helm-toolkit.platform_limits.oneLine" -}}
{{- $s := toString . -}}
{{- $bad := or (include "helm-toolkit.platform_limits.badChars" (dict "s" $s "text" false)) (contains ": " $s) (contains ":\t" $s) (contains " #" $s) (contains "\t#" $s) (hasSuffix ":" $s) (hasPrefix "- " $s) (eq $s "-") (eq $s "?") (hasPrefix "? " $s) -}}
{{- range (list "{" "[" "]" "}" "," "#" "&" "*" "!" "|" ">" "%" "@" "`" "'" "\"") -}}
{{- if hasPrefix . $s -}}{{- $bad = true -}}{{- end -}}
{{- end -}}
{{- if not $bad -}}true{{- end -}}
{{- end -}}

{{- /* Whether the dotted path `pat` (a list's item as "*") lies at or below one of the dotted `patterns` ("*" any one
     key): "true" or "". */ -}}
{{- define "helm-toolkit.platform_limits.covered" -}}
{{- $parts := splitList "." .pat -}}
{{- $hit := false -}}
{{- range .patterns -}}
{{- $q := splitList "." . -}}
{{- if and (not $hit) (le (len $q) (len $parts)) -}}
{{- $ok := true -}}
{{- range $i, $seg := $q -}}
{{- if and (ne $seg "*") (ne $seg (index $parts $i)) -}}{{- $ok = false -}}{{- end -}}
{{- end -}}
{{- if $ok -}}{{- $hit = true -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- if $hit -}}true{{- end -}}
{{- end -}}

{{- /* [{path, key}] of every string under `node` that holds a line break or another character of badChars outside
     the fields of `skip` (in those: a character of badChars with `text` true), and of every map key that holds one
     (key true), anywhere. `rel` names the place in the message ([n] for a list's item), `pat`
     matches it against `skip` ("*" for a list's item). */ -}}
{{- define "helm-toolkit.platform_limits.lineBreaks" -}}
{{- $out := list -}}
{{- if kindIs "map" .node -}}
{{- range $k, $v := .node -}}
{{- $rel := $k -}}
{{- $pat := $k -}}
{{- if $.rel -}}{{- $rel = printf "%s.%s" $.rel $k -}}{{- $pat = printf "%s.%s" $.pat $k -}}{{- end -}}
{{- if include "helm-toolkit.platform_limits.badChars" (dict "s" $k "text" false) -}}
{{- $out = append $out (dict "path" (printf "%s (a key)" (regexReplaceAll "[\\x00-\\x1f\\x{7f}-\\x{9f}\\x{2028}\\x{2029}\\x{feff}\\x{fffe}\\x{ffff}]" $rel "?")) "key" true) -}}
{{- else -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.lineBreaks" (dict "node" $v "rel" $rel "pat" $pat "skip" $.skip) | fromJsonArray) -}}
{{- end -}}
{{- end -}}
{{- else if kindIs "slice" .node -}}
{{- range $i, $v := .node -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.lineBreaks" (dict "node" $v "rel" (printf "%s[%d]" $.rel $i) "pat" (ternary (printf "%s.*" $.pat) "*" (ne $.pat "")) "skip" $.skip) | fromJsonArray) -}}
{{- end -}}
{{- else if and (kindIs "string" .node) (include "helm-toolkit.platform_limits.badChars" (dict "s" .node "text" false)) -}}
{{- if or (not (include "helm-toolkit.platform_limits.covered" (dict "pat" .pat "patterns" .skip))) (include "helm-toolkit.platform_limits.badChars" (dict "s" .node "text" true)) -}}
{{- $out = append $out (dict "path" .rel "key" false) -}}
{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* [path] of every value above the end of the dotted pattern `parts` ("*" any one key) under `node` that is not a
     map: null, "", [] or any other value at a named key; null, "" or [] at a key a "*" reached. */ -}}
{{- define "helm-toolkit.platform_limits.notMaps" -}}
{{- $out := list -}}
{{- if and (gt (len .parts) 1) (kindIs "map" .node) -}}
{{- $head := first .parts -}}
{{- $keys := list -}}
{{- if eq $head "*" -}}
{{- $keys = keys .node | sortAlpha -}}
{{- else if hasKey .node $head -}}
{{- $keys = list $head -}}
{{- end -}}
{{- range $k := $keys -}}
{{- $p := $k -}}
{{- if $.path -}}{{- $p = printf "%s.%s" $.path $k -}}{{- end -}}
{{- $v := get $.node $k -}}
{{- if kindIs "map" $v -}}
{{- $out = concat $out (include "helm-toolkit.platform_limits.notMaps" (dict "node" $v "parts" (rest $.parts) "path" $p) | fromJsonArray) -}}
{{- else if or (ne $head "*") (kindIs "invalid" $v) (and (or (kindIs "string" $v) (kindIs "slice" $v)) (not $v)) -}}
{{- $out = append $out $p -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* The fields set in `values` that the platform must allow, as a JSON list of {id, field, repository}. `prefix` is
     prepended to each field's path in the message ("spec." or "spec.componentValues.<component>."). `order` true: the
     values are an order's own (the umbrella), so the checks for what an order may not set at all apply too: there a
     field counts as set whatever its value, null, "" and [] included (Helm deletes or replaces a chart's default with
     them), except {}, which Helm merges with the default; and a value above such a field that is not a map is
     refused (notMaps). */ -}}
{{- define "helm-toolkit.platform_limits.found" -}}
{{- $data := include "helm-toolkit.platform_limits.data" . | fromJson -}}
{{- $gen := include "helm-toolkit.platform_limits.generated" . | fromJson -}}
{{- $values := .values | default dict -}}
{{- $out := list -}}
{{- if and $values (not (trim (toYaml $values))) -}}
{{- $out = append $out (dict "id" "lineBreaks" "field" (printf "%s (values that toYaml cannot write)" (trimSuffix "." $.prefix))) -}}
{{- end -}}
{{- range $path := $data.lists -}}
{{- range (include "helm-toolkit.platform_limits.matches" (dict "node" $values "parts" (splitList "." $path) "path" "") | fromJsonArray) -}}
{{- if or (and $.order (not (and (kindIs "map" .v) (not .v)))) (include "helm-toolkit.platform_limits.isSet" .v) -}}
{{- $out = append $out (dict "id" $path "field" (printf "%s%s" $.prefix .path)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $path := $data.flags -}}
{{- $v := (include "helm-toolkit.platform_limits.at" (dict "values" $values "path" $path) | fromJson).v -}}
{{- if and (kindIs "bool" $v) $v -}}
{{- $out = append $out (dict "id" (regexReplaceAll "[.](enabled|active)$" $path "") "field" (printf "%s%s" $.prefix $path)) -}}
{{- end -}}
{{- end -}}
{{- range $path, $re := ($data.keyPatterns | default dict) -}}
{{- range (include "helm-toolkit.platform_limits.matches" (dict "node" $values "parts" (splitList "." $path) "path" "") | fromJsonArray) -}}
{{- $at := .path -}}
{{- if kindIs "map" .v -}}
{{- range $k, $_ := .v -}}
{{- if not (regexMatch $re $k) -}}
{{- $out = append $out (dict "id" $path "field" (printf "%s%s.%s (a key)" $.prefix $at (regexReplaceAll "[^A-Za-z0-9_.-]" $k "?"))) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $pod := get $values "pod" | default dict -}}
{{- if kindIs "map" $pod -}}
{{- range (include "helm-toolkit.platform_limits.hostPaths" (dict "node" (get $pod "mounts") "path" (printf "%spod.mounts" $.prefix)) | fromJsonArray) -}}
{{- $out = append $out (dict "id" "pod.mounts.hostPath" "field" (printf "%s (hostPath)" .)) -}}
{{- end -}}
{{- end -}}
{{- $images := get $values "images" | default dict -}}
{{- if kindIs "map" $images -}}
{{- $tags := get $images "tags" | default dict -}}
{{- if kindIs "map" $tags -}}
{{- range $key := keys $tags | sortAlpha -}}
{{- $ref := get $tags $key -}}
{{- if $ref -}}
{{- $repo := include "helm-toolkit.platform_limits.repository" $ref -}}
{{- if not (include "helm-toolkit.platform_limits.allowedRepository" (dict "repo" $repo "registries" $gen.registries)) -}}
{{- $out = append $out (dict "id" "registry" "field" (printf "%simages.tags.%s (%s)" $.prefix $key $repo) "repository" $repo) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $pattern := $gen.singleLine -}}
{{- range (include "helm-toolkit.platform_limits.matches" (dict "node" $values "parts" (splitList "." $pattern) "path" "") | fromJsonArray) -}}
{{- if and (kindIs "string" .v) (not (include "helm-toolkit.platform_limits.oneLine" .v)) -}}
{{- $out = append $out (dict "id" $pattern "field" (printf "%s%s (one line of plain text)" $.prefix .path)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if .order -}}
{{- $set := list -}}
{{- range (concat $data.orderSet $gen.scriptFields $gen.multiLine) -}}
{{- $p := . -}}
{{- $except := false -}}
{{- range $data.orderSetExcept -}}
{{- if or (eq $p .) (hasPrefix (printf "%s." .) $p) -}}{{- $except = true -}}{{- end -}}
{{- end -}}
{{- if and (not $except) (not (has $p $set)) -}}{{- $set = append $set $p -}}{{- end -}}
{{- end -}}
{{- range $pattern := $set -}}
{{- range (include "helm-toolkit.platform_limits.notMaps" (dict "node" $values "parts" (splitList "." $pattern) "path" "") | fromJsonArray) -}}
{{- $out = append $out (dict "id" $pattern "field" (printf "%s%s (not a map)" $.prefix .)) -}}
{{- end -}}
{{- $open := get $data.openKeys $pattern | default list -}}
{{- $off := has $pattern $data.offSwitches -}}
{{- range (include "helm-toolkit.platform_limits.matches" (dict "node" $values "parts" (splitList "." $pattern) "path" "") | fromJsonArray) -}}
{{- $refuse := ternary "" "true" (and (kindIs "map" .v) (not .v)) -}}
{{- if and $refuse $off (kindIs "map" .v) -}}
{{- $refuse = "" -}}
{{- range $k, $x := .v -}}
{{- if not (and (kindIs "bool" $x) (not $x)) -}}{{- $refuse = "true" -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- if and $refuse $open (kindIs "map" .v) -}}
{{- $refuse = "" -}}
{{- range $k, $x := .v -}}
{{- if not (and (has $k $open) (or (kindIs "float64" $x) (kindIs "int" $x) (kindIs "int64" $x))) -}}{{- $refuse = "true" -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- if $refuse -}}
{{- $out = append $out (dict "id" $pattern "field" (printf "%s%s" $.prefix .path)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range (include "helm-toolkit.platform_limits.lineBreaks" (dict "node" $values "rel" "" "pat" "" "skip" (concat $gen.multiLine $data.text $data.textOpen)) | fromJsonArray) -}}
{{- if .key -}}
{{- $out = append $out (dict "id" "lineBreaks" "field" (printf "%s%s" $.prefix .path)) -}}
{{- else -}}
{{- $out = append $out (dict "id" "lineBreaks" "field" (printf "%s%s (a line break or a control character)" $.prefix .path)) -}}
{{- end -}}
{{- end -}}
{{- /* One entry per field: the first rule that refuses it names it. */ -}}
{{- $seen := list -}}
{{- $unique := list -}}
{{- range $out -}}
{{- if not (has .field $seen) -}}
{{- $seen = append $seen .field -}}
{{- $unique = append $unique . -}}
{{- end -}}
{{- end -}}
{{- toJson $unique -}}
{{- end -}}

{{- /* The umbrella's check of an Openstack object's own spec outside componentValues, as a JSON list like `found`'s:
     a character of badChars in any value or key (in the fields of umbrellaMultiLine, with `text` true), and a string
     of umbrellaSingleLine that is not one line of plain text. `values` are the umbrella's values. */ -}}
{{- define "helm-toolkit.platform_limits.foundSpec" -}}
{{- $gen := include "helm-toolkit.platform_limits.generated" . | fromJson -}}
{{- $values := omit (.values | default dict) "componentValues" -}}
{{- $out := list -}}
{{- range $pattern := ($gen.umbrellaSingleLine | default list) -}}
{{- range (include "helm-toolkit.platform_limits.matches" (dict "node" $values "parts" (splitList "." $pattern) "path" "") | fromJsonArray) -}}
{{- if and (kindIs "string" .v) (not (include "helm-toolkit.platform_limits.oneLine" .v)) -}}
{{- $out = append $out (dict "id" $pattern "field" (printf "spec.%s (one line of plain text)" .path)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range (include "helm-toolkit.platform_limits.lineBreaks" (dict "node" $values "rel" "" "pat" "" "skip" ($gen.umbrellaMultiLine | default list)) | fromJsonArray) -}}
{{- if .key -}}
{{- $out = append $out (dict "id" "lineBreaks" "field" (printf "spec.%s" .path)) -}}
{{- else -}}
{{- $out = append $out (dict "id" "lineBreaks" "field" (printf "spec.%s (a line break or a control character)" .path)) -}}
{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* Fails the render when a field of `found` is not allowed by the platform. `root` is the chart's root context. */ -}}
{{- define "helm-toolkit.platform_limits.enforce" -}}
{{- if .found -}}
{{- $data := include "helm-toolkit.platform_limits.data" . | fromJson -}}
{{- $gen := include "helm-toolkit.platform_limits.generated" . | fromJson -}}
{{- $cm := lookup "v1" "ConfigMap" $data.settings.namespace $data.settings.name | default dict -}}
{{- $cmData := get $cm "data" | default dict -}}
{{- $fields := list -}}
{{- range (splitList "\n" (get $cmData "fields" | default "" | toString)) -}}
{{- if trim . -}}{{- $fields = append $fields (trim .) -}}{{- end -}}
{{- end -}}
{{- $registries := $gen.registries -}}
{{- range (splitList "\n" (get $cmData "registries" | default "" | toString)) -}}
{{- if trim . -}}{{- $registries = append $registries (trim .) -}}{{- end -}}
{{- end -}}
{{- $refused := list -}}
{{- range .found -}}
{{- if eq .id "registry" -}}
{{- if not (include "helm-toolkit.platform_limits.allowedRepository" (dict "repo" .repository "registries" $registries)) -}}
{{- $refused = append $refused .field -}}
{{- end -}}
{{- else if not (has .id $fields) -}}
{{- $refused = append $refused (printf "%s [%s]" .field .id) -}}
{{- end -}}
{{- end -}}
{{- if $refused -}}
{{- fail (printf "Only the platform may set %s. The platform allows such a field in the ConfigMap %s/%s: data.fields lists the names in brackets, data.registries more repositories, one per line." (join ", " $refused) $data.settings.namespace $data.settings.name) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* A component chart's check: templates/platform-limits.yaml includes it with the root context. */ -}}
{{- define "helm-toolkit.snippets.platform_limits" -}}
{{- $found := include "helm-toolkit.platform_limits.found" (dict "values" .Values "prefix" "spec." "order" false) | fromJsonArray -}}
{{- include "helm-toolkit.platform_limits.enforce" (dict "found" $found) -}}
{{- end -}}
