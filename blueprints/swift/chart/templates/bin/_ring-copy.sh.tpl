{{/*
Licensed under the Apache License, Version 2.0 (the "License");
*/}}

{{- define "swift.bin.ring_copy" -}}
#!/bin/bash
set -e -o pipefail

echo "=== Swift Copy rings from shared storage ==="

: "${SWIFT_STORAGE_IP:?the address of this node is not set}"
SHARED="{{ if .Values.manifests.pvc }}{{ .Values.ring.shared_storage.mount_path }}{{ end }}"

{{ include "swift.bin.ring_functions" . }}

refuse() {
    echo "ERROR: $*" | tee /tmp/termination-log || true
    exit 1
}

for base in account container object; do
  # Krateo: the ring holds one node. Without this check a second storage node looked healthy and never got any data.
  builder=/etc/swift/${base}.builder
  [[ -f $builder || -z "$SHARED" ]] || builder=$SHARED/${base}.builder
  [[ -f $builder ]] || refuse "there is no $base ring for this node ($SWIFT_STORAGE_IP)." \
    "Swift runs with one storage node here: labels.storage must match that node and no other."
  OTHERS=$(other_nodes $builder)
  [[ -z "$OTHERS" ]] || refuse "the $base ring names the storage node ${OTHERS% }, but this is $SWIFT_STORAGE_IP." \
    "Swift runs with one storage node here: labels.storage must match that node and no other."
  for file in ${base}.ring.gz ${base}.builder; do
    no_directory /etc/swift/$file
    if [[ ! -f /etc/swift/$file ]]; then
      echo "/etc/swift/$file not found, attempting to copy from shared storage."
      cp "$SHARED/$file" /etc/swift/
      echo "Copied $file from shared storage."
    fi
  done
done
echo "The rings name this node ($SWIFT_STORAGE_IP)"
{{- end }}
