#!/usr/bin/env bash
# The charts a check needs, in one .tgz: the umbrella (openstack/), every component chart it names (<component>/) and
# one helm-toolkit/ (a component's own copy is kept only where it differs from that one). check-orders-render reads it;
# hack/check-orders-render/manifests.py splits it into ConfigMaps so that the Job needs no registry.
#
# usage:
#   bundle.sh --version <release> --out <file.tgz> [--repo oci://ghcr.io/krateo-blueprints/charts]
#   bundle.sh --repo-dir <checkout of this repository> --out <file.tgz>
# The first pulls the published charts of that release; the second takes a checkout's charts, versioned 0.0.0-local.
# It reads no order and needs no cluster.
set -euo pipefail
version=""; repo_dir=""; out=""; oci="oci://ghcr.io/krateo-blueprints/charts"
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version=$2; shift 2 ;;
    --repo-dir) repo_dir=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --repo) oci=$2; shift 2 ;;
    *) echo "bundle.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$out" ] || { echo "bundle.sh: --out is required" >&2; exit 2; }
if { [ -n "$version" ] && [ -n "$repo_dir" ]; } || { [ -z "$version" ] && [ -z "$repo_dir" ]; }; then
  echo "bundle.sh: give exactly one of --version and --repo-dir" >&2; exit 2
fi
w=$(mktemp -d "${TMPDIR:-/tmp}/bundle.XXXXXX"); trap 'rm -rf -- "$w"' EXIT
b=$w/b; mkdir "$b"

# components <umbrella dir>: the names in the umbrella's values (.Values.components), rendered, not parsed.
components() {
  local u=$w/names; rm -rf "$u"; cp -R "$1" "$u"
  rm -rf "$u/templates"; mkdir "$u/templates"
  printf '%s\n' '{{- range .Values.components }}{{ printf "# COMPONENT %s\n" .name }}{{- end }}' > "$u/templates/names.yaml"
  local out
  out=$(helm template names "$u" --show-only templates/names.yaml) || return 1
  out=$(printf '%s\n' "$out" | sed -n 's/^# COMPONENT \([a-z0-9-]*\)$/\1/p')
  [ -n "$out" ] || { echo "bundle.sh: the umbrella names no component" >&2; return 1; }
  printf '%s\n' "$out"
}
stamp() { # <dir>: CHART_VERSION replaced, as the publish step stamps a chart
  local f
  for f in "$1/Chart.yaml" "$1/values.yaml" "$1/values.schema.json"; do
    [ -f "$f" ] && sed -i.orig 's/CHART_VERSION/0.0.0-local/g' "$f" && rm -f "$f.orig"
  done
  return 0
}

if [ -n "$repo_dir" ]; then
  [ -f "$repo_dir/blueprints/openstack/chart/Chart.yaml" ] || { echo "bundle.sh: $repo_dir is not a checkout of this repository" >&2; exit 2; }
  cp -R "$repo_dir/blueprints/openstack/chart" "$b/openstack"; rm -rf "$b/openstack/charts"; stamp "$b/openstack"
  cp -R "$repo_dir/charts/helm-toolkit" "$b/helm-toolkit"; stamp "$b/helm-toolkit"
  names=$(components "$b/openstack") || exit 2
  for c in $names; do
    [ -f "$repo_dir/blueprints/$c/chart/Chart.yaml" ] || { echo "bundle.sh: no chart for component $c" >&2; exit 2; }
    cp -R "$repo_dir/blueprints/$c/chart" "$b/$c"; rm -rf "$b/$c/charts"; stamp "$b/$c"
  done
else
  helm pull "$oci/openstack" --version "$version" --untar --untardir "$b" > /dev/null
  names=$(components "$b/openstack") || exit 2
  for c in $names; do
    helm pull "$oci/$c" --version "$version" --untar --untardir "$b" > /dev/null
    [ -f "$b/$c/Chart.yaml" ] || { echo "bundle.sh: the package of $c did not unpack into $c/" >&2; exit 2; }
  done
  # One helm-toolkit: the first copy found; a chart keeps its own only where it differs.
  for d in "$b"/*/charts/helm-toolkit; do
    [ -d "$d" ] || continue
    if [ ! -d "$b/helm-toolkit" ]; then cp -R "$d" "$b/helm-toolkit"; fi
    if diff -r -q "$d" "$b/helm-toolkit" > /dev/null; then rm -rf "$d"; fi
  done
fi
n=$(find "$b" -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ')
# No macOS resource-fork entries (._*): helm would read them as templates.
COPYFILE_DISABLE=1 tar --exclude='._*' -czf "$out" -C "$b" .
echo "bundle.sh: $n charts, $(wc -c < "$out" | tr -d ' ') bytes in $out"
