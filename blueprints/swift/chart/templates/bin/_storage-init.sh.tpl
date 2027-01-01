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
# values every stored object would answer 404, so a device that does not match is refused before a server starts.
HASH_ERRORS=0
HASH_ID=$(grep '^swift_hash_path_' /etc/swift/swift.conf | sort | sha256sum | cut -d' ' -f1)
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
if [ -s "$HASH_FILE" ]; then
    if [ "$(cat "$HASH_FILE")" != "$HASH_ID" ]; then
        echo "ERROR: $STOREDIR was written with another hash path prefix and suffix."
        HASH_ERRORS=$((HASH_ERRORS + 1))
        continue
    fi
elif [ -n "$(ls -d "$STOREDIR"/accounts "$STOREDIR"/containers "$STOREDIR"/objects* 2>/dev/null)" ]; then
    echo "ERROR: $STOREDIR holds Swift data, but not which hash path prefix and suffix it was written with."
    echo "       If it was written with the present ones, put $HASH_ID into $HASH_FILE."
    HASH_ERRORS=$((HASH_ERRORS + 1))
    continue
else
    echo "$HASH_ID" > "$HASH_FILE"
fi

echo "  ✓ $STOREDIR is valid and writable"
done

if [ $HASH_ERRORS -gt 0 ]; then
    echo ""
    echo "Nothing was changed on these devices. To keep their data, give Swift the prefix and suffix it was written with"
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
