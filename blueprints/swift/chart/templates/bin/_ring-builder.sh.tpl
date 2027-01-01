{{/*
Licensed under the Apache License, Version 2.0 (the "License");
*/}}

{{- define "swift.bin.ring_builder" -}}
#!/bin/bash
# Krateo: runs on the storage node, and again at every upgrade. It goes on from the ring that exists and never makes a second
# one: a ring that names another node is refused, because objects stored there would answer 404 from then on.
set -e -o pipefail

export HOME=/tmp

PARTITION_POWER={{ .Values.ring.partition_power }}
REPLICAS={{ .Values.ring.replicas }}
MIN_PART_HOURS={{ .Values.ring.min_part_hours }}
: "${SWIFT_STORAGE_IP:?the address of the storage node is not set}"
LOCAL=/etc/swift
# The volume the proxies read. Empty with manifests.pvc false: then the proxies run on this node and read $LOCAL.
SHARED="{{ if .Values.manifests.pvc }}{{ .Values.ring.shared_storage.mount_path }}{{ end }}"

{{ include "swift.bin.ring_functions" . }}

refuse() {
    echo "ERROR: $*" | tee /dev/termination-log || true
    exit 1
}

echo "Building Swift rings with partition_power=$PARTITION_POWER, replicas=$REPLICAS, min_part_hours=$MIN_PART_HOURS"
echo "Storage IP: $SWIFT_STORAGE_IP"

# Everything happens in a directory of its own. The rings in use are only written once all three are good.
WORK=$(mktemp -d /tmp/rings.XXXXXX)
for RING in account:6202 container:6201 object:6200; do
    PORT=${RING#*:}
    RING=${RING%:*}
    BUILDER=$WORK/$RING.builder

    FROM=""
    for DIR in $SHARED $LOCAL; do
        if [ -f "$DIR/$RING.builder" ]; then
            FROM=$DIR/$RING.builder
            break
        fi
    done
    if [ -n "$FROM" ]; then
        echo "$RING: going on from $FROM"
        cp "$FROM" "$BUILDER"
        OTHERS=$(other_nodes "$BUILDER")
        [ -z "$OTHERS" ] || refuse "the $RING ring ($FROM) names the storage node ${OTHERS% }, but this is $SWIFT_STORAGE_IP." \
            "Swift runs with one storage node here: labels.storage must match that node and no other. Nothing was changed."
    else
        echo "$RING: a new ring"
        swift-ring-builder "$BUILDER" create $PARTITION_POWER $REPLICAS $MIN_PART_HOURS
    fi

    # "name weight" of each device in the values. A device that is in the ring already stays as it is.
    while read -r DEVICE_NAME DEVICE_WEIGHT; do
        [ -n "$DEVICE_NAME" ] || continue
        if [ -n "$FROM" ] && ring_devices "$BUILDER" | grep -xF "$SWIFT_STORAGE_IP $DEVICE_NAME" > /dev/null; then
            continue
        fi
        swift-ring-builder "$BUILDER" add --region 1 --zone 1 --ip "$SWIFT_STORAGE_IP" --port $PORT \
            --device "$DEVICE_NAME" --weight "$DEVICE_WEIGHT" < /dev/null
    done <<'DEVICES'
{{- range $device := .Values.ring.devices }}
{{ $device.name }} {{ $device.weight }}
{{- end }}
DEVICES

    # 1 means that there is nothing to move, or not before min_part_hours are over.
    CODE=0
    swift-ring-builder "$BUILDER" rebalance || CODE=$?
    [ $CODE -le 1 ] || refuse "the $RING ring cannot be balanced, see the log of this pod." \
        "ring.replicas ($REPLICAS) must not be higher than the number of ring.devices. Nothing was changed."
    swift-ring-builder "$BUILDER" write_ring
    swift-ring-builder "$BUILDER" || [ $? = 1 ]
done

# The builder files first, each in one step: a Job that stops in here goes on from the same ring.
for DIR in $SHARED $LOCAL; do
    for RING in account container object; do
        cp "$WORK/$RING.builder" "$DIR/$RING.builder.new"
        mv -f "$DIR/$RING.builder.new" "$DIR/$RING.builder"
    done
done
# Running containers mount each ring as a single file, so it is written in place: a new file would not reach them.
for DIR in $SHARED $LOCAL; do
    for RING in account container object; do
        no_directory "$DIR/$RING.ring.gz"
        cmp -s "$WORK/$RING.ring.gz" "$DIR/$RING.ring.gz" || cat "$WORK/$RING.ring.gz" > "$DIR/$RING.ring.gz"
        chmod 644 "$DIR/$RING.ring.gz"
    done
    ls -la "$DIR"/*.ring.gz "$DIR"/*.builder
done
echo "Ring files created successfully"
{{- end }}
