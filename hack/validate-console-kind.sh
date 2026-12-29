#!/usr/bin/env bash
# componentValues.nova.console.console_kind: spice is refused while libvirt runs this blueprint's own image, whose
# QEMU has no SPICE support (measured 29 Dec 2026; templates/console-kind.yaml says why). Each case renders the
# umbrella and asserts its outcome:
#   absent, novnc, serial                       render
#   spice                                       refused by templates/console-kind.yaml
#   spice, schema skipped                       refused (the guard is a template, not the schema)
#   spice, with publicEndpoints off             refused (nova and libvirt are affected either way)
#   spice with a libvirt image of one's own     renders
#   an empty libvirt image                      refused (empty is not an image)
# A case that cannot render for another reason is a failure, not a pass.
# usage: validate-console-kind.sh <repo>
set -uo pipefail
ROOT=${1:-.}
CHART="$ROOT/blueprints/openstack/chart"
[ -f "$CHART/Chart.yaml" ] || { echo "FAILED MEASUREMENT: no umbrella chart at $CHART"; exit 2; }
[ -f "$CHART/templates/console-kind.yaml" ] || { echo "FAILED MEASUREMENT: no templates/console-kind.yaml"; exit 2; }
command -v helm >/dev/null || { echo "FAIL: helm is required by validate-console-kind.sh and is not installed"; exit 2; }
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cp -R "$CHART" "$work/chart"
sed 's/CHART_VERSION/0.0.0-ci/g' "$work/chart/Chart.yaml" > "$work/Chart.yaml" && mv "$work/Chart.yaml" "$work/chart/Chart.yaml"

GUARD="the libvirt image this blueprint ships has no SPICE support"
fails=0; n=0
check() { # name, expect (ok|guard), helm args...
  local name=$1 expect=$2; shift 2; n=$((n + 1))
  local out rc got
  out=$(helm template t "$work/chart" "$@" 2>&1); rc=$?
  if [ $rc -eq 0 ]; then got=ok
  elif grep -q "$GUARD" <<<"$out"; then got=guard
  else got="other: $(grep -m1 'Error' <<<"$out" | cut -c1-200)"; fi
  if [ "$got" = "$expect" ]; then echo "ok    $name -> $got"
  else echo "FAIL  $name: expected $expect, got $got"; fails=$((fails + 1)); fi
}
K=componentValues.nova.console.console_kind
IMG=componentValues.libvirt.images.tags.libvirt
check "absent"                              ok
check "novnc"                               ok    --set "$K=novnc"
check "serial"                              ok    --set "$K=serial"
check "spice"                               guard --set "$K=spice"
check "spice, schema skipped"               guard --set "$K=spice" --skip-schema-validation
check "spice, publicEndpoints off"          guard --set "$K=spice" --set publicEndpoints.enabled=false
check "spice, a libvirt image of one's own" ok    --set "$K=spice" --set "$IMG=registry.example.test/libvirt-spice:1"
check "spice, an empty libvirt image"       guard --set "$K=spice" --set "$IMG="
check "novnc, a libvirt image of one's own" ok    --set "$K=novnc" --set "$IMG=registry.example.test/libvirt-spice:1"

[ $n -gt 0 ] || { echo "FAILED MEASUREMENT: no case ran"; exit 2; }
[ $fails -eq 0 ] || { echo "FAIL: $fails of $n console-kind case(s) wrong"; exit 1; }
echo "OK: $n console-kind cases: novnc and serial render; spice is refused unless libvirt runs an image of one's own"
