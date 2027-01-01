{{/*
Licensed under the Apache License, Version 2.0 (the "License");
*/}}

{{- define "swift.bin.storage_init" -}}
#!/bin/bash
set -e

export HOME=/tmp

echo "=== Swift Storage Validation ==="

# Create swift user if it doesn't exist
getent group swift >/dev/null || groupadd -r swift
getent passwd swift >/dev/null || useradd -r -g swift -d /var/lib/swift -s /sbin/nologin swift

# Create required directories
mkdir -p /var/cache/swift /var/run/swift /var/lock /var/log/swift

# Validate storage devices from values.yaml
ERRORS=0
# Krateo (#228): each device keeps a fingerprint of the hash path prefix and suffix its data was written with. With other
# values every stored object would answer 404, so a device that holds data and does not match is refused before a server starts.
# First every device is checked, then the ones without data get their fingerprint: a refusal leaves no mark on any of them.
HASH_ERRORS=0
UNMARKED=()
# From the two values, not from how the lines are written: another layout of the file must not change the fingerprint.
HASH_VALUES=$(sed -n -E 's/^swift_hash_path_(prefix|suffix)[[:space:]]*[=:][[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1=\2/p' /etc/swift/swift.conf | LC_ALL=C sort)
if [ "$(echo "$HASH_VALUES" | cut -d= -f1 | tr '\n' ' ')" != "prefix suffix " ]; then
    echo "ERROR: /etc/swift/swift.conf does not hold one hash path prefix and one suffix."
    exit 1
fi
HASH_ID=$(echo "$HASH_VALUES" | sha256sum | cut -d' ' -f1)

# Prints the first thing found that Swift stored on the device $1, or nothing. Swift's programs create accounts, containers and
# objects* themselves, with files for their own use, so only a directory INSIDE them is data. A device that cannot be read fails
# here: it must never pass for an empty one.
stored_data() {
    local dir found
    for dir in "$1"/accounts "$1"/containers "$1"/objects* "$1"/async_pending* "$1"/quarantined; do
        [ -e "$dir" ] || continue
        found=$(find "$dir" -mindepth 1 -type d -print -quit) || return 1
        [ -z "$found" ] || { echo "$found"; return 0; }
    done
}

# A shell loop, not one block per device: `continue` outside a loop does nothing, so a device that failed a check went on.
for DEVICE_NAME in{{ range $device := .Values.ring.devices }} "{{ $device.name }}"{{ end }}; do
STOREDIR="/srv/node/${DEVICE_NAME}"

echo "Checking device: $DEVICE_NAME at $STOREDIR"

if [ ! -d "$STOREDIR" ]; then
    echo "ERROR: Storage directory $STOREDIR does not exist!"
    echo "       Please mount your storage device to $STOREDIR before deploying Swift."
    ERRORS=$((ERRORS + 1))
    continue
fi

# Check if it's a mountpoint or at least writable
if ! touch "$STOREDIR/.swift_test" 2>/dev/null; then
    echo "ERROR: Storage directory $STOREDIR is not writable!"
    ERRORS=$((ERRORS + 1))
    continue
fi
rm -f "$STOREDIR/.swift_test"

HASH_FILE="$STOREDIR/.hash-path-id"
MARK=""
if [ -e "$HASH_FILE" ] && ! MARK=$(cat "$HASH_FILE"); then
    echo "ERROR: $HASH_FILE cannot be read."
    ERRORS=$((ERRORS + 1))
    continue
fi
if [ "$MARK" != "$HASH_ID" ]; then
    if ! DATA=$(ls -A "$STOREDIR" > /dev/null && stored_data "$STOREDIR"); then
        echo "ERROR: $STOREDIR cannot be read, so it is not known whether it holds data."
        ERRORS=$((ERRORS + 1))
        continue
    elif [ -z "$DATA" ]; then
        # New or replaced, or marked while the values were wrong and never used.
        UNMARKED+=("$STOREDIR")
    elif [ -n "$MARK" ]; then
        echo "ERROR: $STOREDIR was written with another hash path prefix and suffix."
        HASH_ERRORS=$((HASH_ERRORS + 1))
        continue
    else
        echo "ERROR: $STOREDIR holds Swift data, but not which hash path prefix and suffix it was written with."
        echo "       If it was written with the present ones, put $HASH_ID into $HASH_FILE."
        HASH_ERRORS=$((HASH_ERRORS + 1))
        continue
    fi
fi

echo "  ✓ $STOREDIR is valid and writable"
done

if [ $HASH_ERRORS -gt 0 ]; then
    echo ""
    echo "Nothing was changed on any device. To keep their data, give Swift the prefix and suffix it was written with"
    echo "(conf.swift.swift_hash_path_prefix and swift_hash_path_suffix). Use empty devices for a new installation."
    exit 1
fi

if [ $ERRORS -gt 0 ]; then
    echo ""
    echo "=========================================="
    echo "STORAGE VALIDATION FAILED"
    echo "=========================================="
    echo ""
    echo "Swift requires pre-mounted storage devices."
    echo "Swift runs with one storage node here: labels.storage must match that node and no other."
    echo "Please prepare your storage before deploying:"
    echo ""
    echo "For production (real disks):"
    echo "  mkfs.xfs /dev/sdX"
    echo "  mkdir -p /srv/node/sdX"
    echo "  mount /dev/sdX /srv/node/sdX"
    echo ""
    echo "For testing (loop devices):"
    echo "  truncate -s 1G /var/lib/swift/sdb1.img"
    echo "  losetup /dev/loop0 /var/lib/swift/sdb1.img"
    echo "  mkfs.xfs /dev/loop0"
    echo "  mkdir -p /srv/node/sdb1"
    echo "  mount /dev/loop0 /srv/node/sdb1"
    echo ""
    exit 1
fi

# Every device passed. A pod that is stopped in here leaves some devices marked and the others empty; the next one goes on.
for STOREDIR in "${UNMARKED[@]}"; do
    echo "$HASH_ID" > "$STOREDIR/.hash-path-id.new"
    sync "$STOREDIR/.hash-path-id.new"
    mv -f "$STOREDIR/.hash-path-id.new" "$STOREDIR/.hash-path-id"
    sync "$STOREDIR"
    echo "  $STOREDIR holds no data: marked with the fingerprint of the present prefix and suffix"
done

# Set permissions
chown -R swift:swift /srv/node /var/cache/swift /var/run/swift /var/lock /var/log/swift
chmod -R 755 /srv/node /var/cache/swift

echo ""
echo "=== Storage directories ==="
ls -la /srv/node/

echo ""
echo "=== Mount points ==="
mount | grep /srv/node || echo "(No dedicated mounts found - using directory storage)"

echo ""
echo "Storage validation complete - all devices ready"
{{- end }}
