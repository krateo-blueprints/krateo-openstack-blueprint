{{- /* Krateo blueprint addition (#445): the configmap-bin-hash of ONE workload, over only the mariadb-bin keys it mounts.

       Upstream hashes the whole rendered configmap-bin.yaml into every workload that mounts mariadb-bin. That
       ConfigMap also carries scripts the server never runs: mariadb_controller.py (the controller Deployment's),
       test.sh (the test pod's), mariadb-wait-for-cluster.py (the cluster-wait Job's) and the backup scripts. So a change
       to any of them rolled the server StatefulSet, and with one replica that is a database outage. #335's controller
       heartbeat was one of the two changes that would have restarted MariaDB on the 0.3.71 -> 0.3.74 upgrade
       (measured on GKE, r074: down about 70 s, Keystone's token API failing for about 2 minutes); the other, #422's
       credential ExternalSecret hashes, is #449.

       usage: tuple (list "start.py" "health.sh") $ | include "mariadb.bin_hash"
       The value is the sha256 of the JSON of exactly those keys of the RENDERED mariadb-bin (the ConfigMap itself, read
       back from its own template, so the hash cannot drift from what is mounted), quoted like helm-toolkit.utils.hash.
       A key listed but not rendered contributes nothing (manifests.configmap_bin off renders none: the hash of {} then,
       as upstream's was of an empty file). Each workload's list is its subPath mounts of mariadb-bin;
       hack/validate-mariadb-bin-hash.py changes every key's source one at a time and fails unless a workload's pod
       template changes exactly when a key it mounts changes. */ -}}
{{- define "mariadb.bin_hash" -}}
{{- $keys := index . 0 -}}
{{- $ctx := index . 1 -}}
{{- $tpl := $ctx.Template.Name | replace (base $ctx.Template.Name) "configmap-bin.yaml" -}}
{{- $cm := include $tpl $ctx | fromYaml -}}
{{- $data := $cm.data | default dict -}}
{{- $picked := dict -}}
{{- range $k := $keys -}}
{{- if hasKey $data $k -}}{{- $_ := set $picked $k (index $data $k) -}}{{- end -}}
{{- end -}}
{{- $picked | toJson | sha256sum | quote -}}
{{- end -}}

{{- /* The mariadb-bin keys the server StatefulSet's containers mount (statefulset.yaml, subPath). Upstream also mounts a
       stop.sh, which no template creates and nothing calls: the kubelet put an empty directory there. The mount is removed.
       The server is stopped by start.py, which gets the SIGTERM and waits for mariadbd to end. */ -}}
{{- define "mariadb.server_bin_keys" -}}
{{- list "start.py" "health.sh" | toJson -}}
{{- end -}}
