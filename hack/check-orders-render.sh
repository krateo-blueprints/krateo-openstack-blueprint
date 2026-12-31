#!/usr/bin/env bash
# Render the Openstack orders of a cluster with a release's charts, where the orders are, and write one line per order
# and component to a file: it renders, the refused field paths and rule names, or "not measured". No value of an order
# is printed. hack/check-orders-render/README.md says how to read the result and what it does not cover.
#
# usage:
#   hack/check-orders-render.sh --context <kube context> --orders-namespace <ns> [--orders-namespace <ns>...] \
#     --version <release> --image-digest sha256:<hex> --helm-image-digest sha256:<hex> --out <new file>
# options:
#   --platform-settings read|skip   read the platform's ConfigMap of allowed fields (default skip: a field it allows
#                                   is reported as refused)
#   --partial       go on although a namespace that was not given has orders
#   --allow-empty   a namespace without an order is not an error
#   --bundle <file.tgz>             a bundle made before (bundle.sh) instead of the published charts of --version
#   --chart-dir <checkout>          the charts of a checkout (then --version is 0.0.0-local)
#   --image, --helm-image, --jobs, --memory, --work-size, --cpu, --deadline-seconds: as manifests.py takes them
#
# It makes a namespace for this run alone (check-orders-render-<run id>), asks the API server to check every object
# (kubectl create --dry-run=server), creates them, waits for the result, and deletes everything it made, whatever
# happened (also on Ctrl-C, a hang-up or SIGTERM). Then it reads by label that nothing is left.
# The result names namespaces and orders: it goes to --out (mode 600) only. The terminal gets counts.
# Exit: 0 when every order was measured (whatever was found) and nothing is left; 2 otherwise.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/check-orders-render
usage() { echo "check-orders-render: $1" >&2; exit 2; }
ctx=""; version=""; out=""; bundle=""; chart_dir=""; partial=0; limit=3600; given=(); pass=()
while [ $# -gt 0 ]; do
  case "$1" in
    --partial) partial=1; shift; continue ;;
    --allow-empty) pass+=("$1"); shift; continue ;;
  esac
  [ $# -ge 2 ] || usage "$1 needs a value"
  case "$1" in
    --context) ctx=$2 ;;
    --orders-namespace) given+=("$2") ;;
    --version) version=$2 ;;
    --out) out=$2 ;;
    --bundle) bundle=$2 ;;
    --chart-dir) chart_dir=$2; version=${version:-0.0.0-local} ;;
    --deadline-seconds) limit=$2; pass+=("$1" "$2") ;;
    --image-digest|--helm-image-digest|--platform-settings|--image|--helm-image|--jobs|--memory|--work-size|--cpu) pass+=("$1" "$2") ;;
    *) usage "unknown argument $1" ;;
  esac; shift 2
done
[ -n "$ctx" ] && [ -n "$version" ] && [ -n "$out" ] && [ ${#given[@]} -gt 0 ] \
  || usage "--context, --orders-namespace, --version and --out are required"
[[ $limit =~ ^[0-9]+$ ]] || usage "--deadline-seconds is not a number"
for t in python3 kubectl helm; do command -v "$t" > /dev/null || usage "$t is not on PATH"; done
umask 077
( set -C; : > "$out" ) 2> /dev/null || usage "--out must be a new file in a directory that exists"

id=$(python3 -c 'import secrets; print(secrets.token_hex(4))')
name=check-orders-render-$id; mine="app.kubernetes.io/instance=$name"
kinds=serviceaccounts,roles.rbac.authorization.k8s.io,rolebindings.rbac.authorization.k8s.io,networkpolicies.networking.k8s.io,configmaps,jobs.batch,pods
cilium=""; started=0; waiter=""; tmp=$(mktemp -d "${TMPDIR:-/tmp}/check-orders-render.XXXXXX")
k() { kubectl --context "$ctx" --request-timeout=60s "$@"; }
note() { printf '%s\n' "$1" >> "$out"; }
stop() { # <what, without a name of a namespace or an order> [file with the details, for the result file only]
  note "not measured: $1"; [ -z "${2:-}" ] || cat "$2" >> "$out"
  echo "check-orders-render: not measured: $1 (details in $out)" >&2; exit 2; }

# Everything of this run, and nothing else, carries its label: what is deleted is found by it, never by a name that
# somebody else could have used.
clean() {
  local ns bad=0 left
  k delete namespaces -l "$mine" --ignore-not-found --timeout=50s > "$tmp/delete.log" 2>&1 || bad=1
  for ns in "${given[@]}" krateo-system; do
    k delete rolebindings.rbac.authorization.k8s.io,roles.rbac.authorization.k8s.io -n "$ns" -l "$mine" \
      --ignore-not-found > "$tmp/delete.log" 2>&1 || bad=1
  done
  for _ in $(seq "${CHECK_ORDERS_CLEAN_TRIES:-24}"); do          # a namespace ends when its pods have ended
    if left=$({ k get namespaces -l "$mine" -o name && k get "$kinds$cilium" -A -l "$mine" -o name; } 2> /dev/null); then
      [ -n "$left" ] || return 0
      bad=0
    else bad=1; left=""; fi
    sleep "${CHECK_ORDERS_POLL_SECONDS:-5}"
  done
  if [ "$bad" = 1 ]; then note "clean-up NOT proven: the objects with the label $mine cannot be read"
  else note "clean-up FAILED: left with the label $mine:"; note "$left"; fi
  return 1
}
finish() {
  local rc=$?
  trap - EXIT; trap '' INT TERM HUP
  if [ -n "$waiter" ]; then kill "$waiter" 2> /dev/null || true; wait "$waiter" 2> /dev/null || true; fi
  if [ "$started" = 1 ]; then
    if clean; then echo "check-orders-render: everything it made is deleted (read by label: nothing is left)" >&2
    else echo "check-orders-render: CLEAN-UP FAILED: see the end of $out; label $mine" >&2; rc=2; fi
  fi
  rm -rf -- "$tmp"
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP

# ---- namespaces with orders that were not given: names only (the API server's table, no spec) ------------------------
k get openstacks.composition.krateo.io -A --no-headers > "$tmp/orders" 2> "$tmp/err" \
  || stop "the orders of the cluster cannot be counted" "$tmp/err"
printf '%s\n' "${given[@]}" > "$tmp/given"
awk 'NR==FNR { g[$1]=1; next } !($1 in g) { n[$1]++ } END { for (x in n) print "NOT CHECKED: namespace " x " has " n[x] " orders and was not given" }' \
  "$tmp/given" "$tmp/orders" | sort > "$tmp/forgotten"
missing=$(wc -l < "$tmp/forgotten" | tr -d ' ')
if [ "$missing" -gt 0 ] && [ "$partial" = 0 ]; then
  stop "$missing namespaces with orders were not given (give them, or --partial)" "$tmp/forgotten"
fi

# ---- the objects ---------------------------------------------------------------------------------------------------
if [ -z "$bundle" ]; then
  bundle=$tmp/bundle.tgz
  if [ -n "$chart_dir" ]; then src=(--repo-dir "$chart_dir"); else src=(--version "$version"); fi
  bash "$here/bundle.sh" "${src[@]}" --out "$bundle" > "$tmp/bundle.log" 2>&1 || stop "the bundle could not be made" "$tmp/bundle.log"
fi
sha=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$bundle") \
  || stop "the bundle cannot be read"
k get endpointslices.discovery.k8s.io -n default -l kubernetes.io/service-name=kubernetes -o json > "$tmp/slices" 2> "$tmp/err" \
  || stop "the API server's addresses cannot be read" "$tmp/err"
apis=$(python3 -c '
import json, sys
for s in json.load(open(sys.argv[1]))["items"]:
    for e in s.get("endpoints") or []:
        for a in e["addresses"]:
            for p in s["ports"]:
                print("--api-server\n" + ("[%s]:%d" if ":" in a else "%s:%d") % (a, p["port"]))' "$tmp/slices" 2> /dev/null) || apis=""
[ -n "$apis" ] || stop "the API server's addresses cannot be read"
while IFS= read -r x; do pass+=("$x"); done <<< "$apis"
crd=$(k get crd ciliumnetworkpolicies.cilium.io --ignore-not-found -o name 2> "$tmp/err") || stop "the cluster's CRDs cannot be read" "$tmp/err"
[ -z "$crd" ] || { cilium=,ciliumnetworkpolicies.cilium.io; pass+=(--cilium); }
for ns in "${given[@]}"; do pass+=(--orders-namespace "$ns"); done
python3 "$here/manifests.py" --run-id "$id" --print-namespace > "$tmp/namespace.json"
python3 "$here/manifests.py" --run-id "$id" --version "$version" --bundle "$bundle" "${pass[@]}" > "$tmp/check.json" 2> "$tmp/err" \
  || stop "the objects cannot be made" "$tmp/err"

# ---- create ----------------------------------------------------------------------------------------------------------
found=$(k get namespace "$name" --ignore-not-found -o name 2> "$tmp/err") || stop "the run's namespace cannot be looked up" "$tmp/err"
[ -z "$found" ] || stop "a namespace of this run's name exists already"
k create --dry-run=server -f "$tmp/namespace.json" > /dev/null 2> "$tmp/err" || stop "the API server refuses the run's namespace" "$tmp/err"
started=1
k create -f "$tmp/namespace.json" > /dev/null 2> "$tmp/err" || stop "the run's namespace could not be created" "$tmp/err"
# A right, a policy or a pod that something else puts there would undo what the new namespace is for.
other=$(k get roles.rbac.authorization.k8s.io,rolebindings.rbac.authorization.k8s.io,networkpolicies.networking.k8s.io,pods$cilium -n "$name" -o name 2> "$tmp/err") \
  || stop "the run's namespace cannot be read" "$tmp/err"
[ -z "$other" ] || { printf '%s\n' "$other" > "$tmp/other"; stop "something else put objects into the run's new namespace" "$tmp/other"; }
k create --dry-run=server -f "$tmp/check.json" > /dev/null 2> "$tmp/err" || stop "the API server refuses an object of the run" "$tmp/err"
k create -f "$tmp/check.json" > /dev/null 2> "$tmp/err" || stop "the run's objects could not be created" "$tmp/err"
echo "check-orders-render: run $id, charts $version, bundle sha256 $sha; waiting for the result" >&2

# ---- the result ------------------------------------------------------------------------------------------------------
cat "$tmp/forgotten" >> "$out"
rc=0
bash "$here/wait.sh" --context "$ctx" --run-id "$id" --version "$version" --bundle-sha256 "$sha" \
  --timeout-seconds $((limit + 300)) >> "$out" 2> "$tmp/err" &
waiter=$!; wait "$waiter" || rc=$?; waiter=""
said=$(grep -E '^(summary: [0-9]+ orders|not measured: |tool error: |control FAILED)' "$out" | grep -v 'namespace' | tail -n 1) || said="no summary"
echo "check-orders-render: $said" >&2
[ "$missing" = 0 ] || echo "check-orders-render: $missing namespaces with orders were NOT checked (--partial)" >&2
echo "check-orders-render: the lines are in $out" >&2
[ "$rc" = 0 ] || exit 2
