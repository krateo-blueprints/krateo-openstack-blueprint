{{/*
Licensed under the Apache License, Version 2.0 (the "License");
*/}}

{{- /* Krateo: shared by ring-builder.sh and ring-copy.sh. */}}
{{- define "swift.bin.ring_functions" -}}
# Prints "address device" for every device in the builder file $1. A file that cannot be read stops the script.
ring_devices() {
    local out
    out=$(swift-ring-builder "$1") || [ $? = 1 ] || return 1   # 1 is a warning
    echo "$out" | awk '/^Devices:/ {table = 1; next} table && NF >= 7 {sub(/:[0-9]+$/, "", $4); gsub(/[][]/, "", $4); print $4, $6}'
}

# Prints the addresses in the builder file $1 that are not this node's.
other_nodes() {
    local devices
    devices=$(ring_devices "$1") || return 1
    echo "$devices" | awk -v ip="$SWIFT_STORAGE_IP" 'NF && $1 != ip {print $1}' | sort -u | tr '\n' ' '
}

# kubelet makes an empty directory when a container mounts a ring file that is not there yet. It would stay in the way.
no_directory() {
    [ ! -d "$1" ] || rmdir "$1"
}
{{- end }}
