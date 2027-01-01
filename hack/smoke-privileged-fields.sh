#!/usr/bin/env bash
# Fields that only the platform may set, on a real API server: openstack-capabilities' policy (privilegedFields) and
# the render-time check's opt-in, which `helm template` without a cluster cannot reach.
#
#   hack/smoke-privileged-fields.sh <kube-context> [repo-root]
#
# Needs a disposable cluster (kind is enough) and its own kubeconfig: it installs openstack-capabilities, creates
# namespaces, roles and a ConfigMap in krateo-system, and removes them at the end. Where the cluster serves no
# composition.krateo.io kinds, it serves stand-ins (Openstack, Keystone and a kind outside the list) whose spec keeps
# unknown fields; on a cluster with the blueprint installed it uses the served kinds as they are.
# Every request is sent as another identity (--as), so the policy's authorizer check sees exactly that identity:
#   plain    every verb on every resource of composition.krateo.io ('*' / '*', as platform roles grant it)
#   holder   the same, and the ClusterRole openstack-privileged-fields
#   the umbrella's controller, system:serviceaccount:krateo-system:openstacks-v<version>, and an account of the same
#   name in another namespace, both with the rights of plain.
# A policy is enforced some time after it is created or changed, and `helm --wait` does not wait for that: after every
# install and upgrade the run asks one certain refusal once a second until it is refused (at most 180 s) before any
# case, and while the policy itself is updated it asks throughout: the refusal must never pass.
# Prints one row per case (case, expected, got) and exits 1 on any difference. It also MEASURES, in rows that start
# with "measure" and decide nothing:
#   - the seconds until the policy refuses, after install, after an upgrade and after going back;
#   - that the API server accepts the policy (its CEL cost estimate), how many validations it holds, and the type
#     checker's warnings;
#   - the full text of a refusal as the user sees it from kubectl, and, where core-provider serves the umbrella, as the
#     order's status shows it when its render is refused;
#   - the controller's account name for a pre-release version (this run installs one), and, where core-provider runs
#     the umbrella, the name of the account it really uses beside the name the chart derives for that version.
#   - whether a null in componentValues is stored as the order holds it, and, where core-provider serves the umbrella,
#     whether it reaches the component object.
#   - whether keys the umbrella's schema does not declare (credentials, components) are kept in an order, through the
#     Openstack CRD as core-provider's generator makes it (needs go: hack/umbrella-crd-size).
# The cluster's Openstack definition must know every field of this version: a field it drops or refuses fails the run, so
# that no row goes missing quietly. OLDER_DEFINITION=1, for a run against an earlier release's definition, measures
# those fields instead.
# Needs kubectl, helm, go, and python3 with PyYAML.
set -euo pipefail
CTX="${1:?usage: $0 <kube-context> [repo-root]}"
ROOT="$(cd "${2:-.}" && pwd)"
VERSION="0.0.0-smoke.G1a2"
CONTROLLER="openstacks-v0-0-0-smoke-g1a2"
NS="pf-smoke"
W="$(mktemp -d)"
k() { kubectl --context "$CTX" "$@"; }
rows=0
bad=0
measure() { printf 'measure\t%s\t%s\n' "$1" "$2"; }
row() {
  rows=$((rows + 1))
  if [ "$2" = "$3" ]; then printf 'ok\t%s\t%s\n' "$1" "$2"; else bad=$((bad + 1)); printf 'FAIL\t%s\twant %s\tgot %s\n' "$1" "$2" "$3"; fi
}
# The rows below need a field that the served definition does not take as sent: <what> <what came back>.
absent() {
  if [ -n "${OLDER_DEFINITION:-}" ]; then measure "$1" "$2"; else row "$1" taken "${2:-dropped}"; fi
}
# allowed|denied for a server-side dry run of `kubectl <verb> -f <file>` as <identity>.
try() {
  local who="$1" verb="$2" file="$3" out
  if out="$(k "$verb" --dry-run=server --as "$who" -f "$file" 2>&1)"; then echo allowed; return; fi
  case "$out" in
    *"Only the platform may set"*) echo denied ;;
    *) echo "error: ${out:0:200}" ;;
  esac
}
# The release first (its objects live in the namespaces), then the ConfigMap, then the namespaces this run created.
cleanup() {
  helm --kube-context "$CTX" uninstall pf-smoke-caps --wait >/dev/null 2>&1 || true
  k -n krateo-system delete configmap openstack-platform-limits --ignore-not-found >/dev/null 2>&1 || true
  k delete namespace "$NS" pf-smoke-other --ignore-not-found --wait=false >/dev/null 2>&1 || true
  for ns in ${created:-}; do
    case "$ns" in "$NS"|pf-smoke-other) ;; *) k delete namespace "$ns" --ignore-not-found --wait=false >/dev/null 2>&1 || true ;; esac
  done
  for crd in ${stubbed:-}; do k delete crd "$crd" --ignore-not-found --wait=false >/dev/null 2>&1 || true; done
  rm -rf "${W:?}"
}
trap cleanup EXIT

# ---- the cluster ------------------------------------------------------------------------------------------------------
# Namespaces this run creates are removed at the end; ones that exist already are left alone.
created=""
ensure_ns() {
  k get namespace "$1" >/dev/null 2>&1 && return
  k create namespace "$1" >/dev/null
  created="$created $1"
}
ensure_ns krateo-system
ensure_ns "$NS"
ensure_ns pf-smoke-other
standin() {
  local kind="$1" plural="$2"
  k get crd "$plural.composition.krateo.io" >/dev/null 2>&1 && return
  cat <<EOF | k apply -f - >/dev/null
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: $plural.composition.krateo.io
spec:
  group: composition.krateo.io
  scope: Namespaced
  names:
    kind: $kind
    plural: $plural
    singular: $(echo "$kind" | tr '[:upper:]' '[:lower:]')
  versions:
    - name: v1
      served: true
      storage: true
      schema:
        openAPIV3Schema:
          type: object
          properties:
            spec:
              type: object
              x-kubernetes-preserve-unknown-fields: true
EOF
}
# A CRD of another group that this run serves for itself, removed at the end.
stubbed=""
stub_crd() { # <kind> <plural> <group>
  k get crd "$2.$3" >/dev/null 2>&1 && return
  cat <<EOF | k apply -f - >/dev/null
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: $2.$3
spec:
  group: $3
  scope: Namespaced
  names:
    kind: $1
    plural: $2
    singular: $(echo "$1" | tr '[:upper:]' '[:lower:]')
  versions:
    - name: v1
      served: true
      storage: true
      schema:
        openAPIV3Schema:
          type: object
          x-kubernetes-preserve-unknown-fields: true
EOF
  stubbed="$stubbed $2.$3"
  k wait --for condition=Established "crd/$2.$3" --timeout=60s >/dev/null
}
standin Openstack openstacks
standin Keystone keystones
standin Otherkind otherkinds
k wait --for condition=Established crd/openstacks.composition.krateo.io crd/keystones.composition.krateo.io \
  crd/otherkinds.composition.krateo.io --timeout=60s >/dev/null
apiv() { k get crd "$1.composition.krateo.io" -o jsonpath='{.spec.versions[?(@.storage==true)].name}'; }
OS_V="$(apiv openstacks)"
KS_V="$(apiv keystones)"
OT_V="$(apiv otherkinds)"

# ---- the chart and the identities -------------------------------------------------------------------------------------
cp -R "$ROOT/blueprints/openstack/capabilities" "$W/caps"
sed -i.bak "s/CHART_VERSION/$VERSION/" "$W/caps/Chart.yaml"
# Every namespace the chart renders an object into (openstack-system for portalVisibility, among others) must exist.
if ! helm template pf-smoke-caps "$W/caps" >"$W/caps.yaml" 2>"$W/caps.err"; then
  row "the capabilities chart renders" rendered "refused: $(head -c 400 "$W/caps.err")"
  exit 1
fi
caps_ns="$(awk '$1 == "namespace:" {gsub(/"/, "", $2); print $2}' "$W/caps.yaml" | sort -u)"
[ -n "$caps_ns" ] || { row "the capabilities chart renders namespaced objects" some none; exit 1; }
for ns in $caps_ns; do ensure_ns "$ns"; done
measure "namespaces the capabilities chart writes to" "$(echo $caps_ns)"
if out="$(helm --kube-context "$CTX" upgrade --install pf-smoke-caps "$W/caps" --wait 2>&1)"; then
  row "the API server accepts the policy (its CEL cost estimate included)" accepted accepted
else
  row "the API server accepts the policy (its CEL cost estimate included)" accepted "refused: ${out:0:400}"
  exit 1
fi
measure "validations in the policy" "$(k get validatingadmissionpolicy openstack-privileged-fields -o jsonpath='{.spec.validations}' | grep -o '"expression"' | wc -l | tr -d ' ')"
# The type checker's result belongs to the generation it reports: read it once the API server has observed the
# policy as it is now.
observed() { # <timeout s>: 0 once status.observedGeneration equals metadata.generation
  local start=$SECONDS g o
  while [ $((SECONDS - start)) -lt "$1" ]; do
    g="$(k get validatingadmissionpolicy openstack-privileged-fields -o jsonpath='{.metadata.generation}' 2>/dev/null || true)"
    o="$(k get validatingadmissionpolicy openstack-privileged-fields -o jsonpath='{.status.observedGeneration}' 2>/dev/null || true)"
    [ -n "$g" ] && [ "$g" = "$o" ] && return 0
    sleep 1
  done
  return 1
}
if observed 120; then
  warn="$(k get validatingadmissionpolicy openstack-privileged-fields -o jsonpath='{.status.typeChecking.expressionWarnings}')"
  warn="${warn:0:2000}"
  row "the type checker has no warnings for the policy" none "${warn:-none}"
else
  row "the API server observes the policy's generation within 120 s" observed "not observed"
fi
row "controller binding names the pre-release version's account exactly" "krateo-system/$CONTROLLER" \
  "$(k get clusterrolebinding openstack-privileged-fields-controller -o jsonpath='{.subjects[0].namespace}/{.subjects[0].name}')"
# Where core-provider runs the umbrella: the account it really uses, against the name the chart derives for its version.
if k get crd compositiondefinitions.core.krateo.io >/dev/null 2>&1; then
  real="$(k get serviceaccount -A -o jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name}{"\n"}{end}' | grep -E '/(openstacks-v|cdc-pool-)' || true)"
  measure "core-provider's umbrella controller accounts" "${real:-none}"
  for cdv in $(k get crd openstacks.composition.krateo.io -o jsonpath='{.spec.versions[*].name}' 2>/dev/null); do
    measure "served version $cdv: derived account" "openstacks-$cdv"
  done
else
  measure "core-provider's umbrella controller accounts" "not measured: core-provider is not installed"
fi
cat <<EOF | k apply -f - >/dev/null
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: pf-smoke-every-composition-verb
rules:
  - apiGroups:
      - composition.krateo.io
    resources:
      - "*"
    verbs:
      - "*"
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: pf-smoke-every-composition-verb
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: pf-smoke-every-composition-verb
subjects:
  - kind: User
    name: plain
  - kind: User
    name: holder
  - kind: ServiceAccount
    namespace: krateo-system
    name: $CONTROLLER
  - kind: ServiceAccount
    namespace: pf-smoke-other
    name: $CONTROLLER
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: pf-smoke-holder
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: openstack-privileged-fields
subjects:
  - kind: User
    name: holder
EOF
SA="system:serviceaccount:krateo-system:$CONTROLLER"
SA_OTHER="system:serviceaccount:pf-smoke-other:$CONTROLLER"

obj() { # <file> <apiVersion> <kind> <name> <spec as YAML, indented 2>
  { printf 'apiVersion: composition.krateo.io/%s\nkind: %s\nmetadata:\n  name: %s\n  namespace: %s\nspec:\n' "$2" "$3" "$4" "$NS"
    printf '%s\n' "$5" | sed 's/^/  /'; } > "$1"
}

# A policy is enforced some time after it is created or changed (the API server compiles it), and `helm --wait` does
# not wait for that. Before any case: one certain refusal, asked once a second, at most 180 s.
obj "$W/probe.yaml" "$OS_V" Openstack pf-probe "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    extraObjects:\n      - kind: ConfigMap\n        apiVersion: v1\n        metadata:\n          name: x')"
probe() { # refused|allowed|error: the certain refusal, as plain, server dry run
  local out
  if out="$(k create --dry-run=server --as plain -f "$W/probe.yaml" 2>&1)"; then echo allowed; return; fi
  case "$out" in *"Only the platform may set"*) echo refused ;; *) echo error ;; esac
}
wait_enforced() { # <when>
  local start=$SECONDS
  while [ $((SECONDS - start)) -lt 180 ]; do
    if [ "$(probe)" = refused ]; then
      measure "seconds until the policy refuses ($1)" "$((SECONDS - start))"
      return 0
    fi
    sleep 1
  done
  row "the policy refuses within 180 s ($1)" refused "not after 180 s"
  exit 1
}
# Through a change of the policy: the certain refusal, asked once a second while helm runs, until the API server has
# observed the new generation, and 20 s more (observedGeneration comes from the type checker, not from the part that
# refuses), must never pass. <label> <helm upgrade arguments...>
during_update() {
  local label="$1" start=$SECONDS passes=0 asked=0 when="" pid r seen
  shift
  helm --kube-context "$CTX" upgrade pf-smoke-caps "$W/caps" --wait "$@" >"$W/upgrade.log" 2>&1 &
  pid=$!
  while kill -0 "$pid" 2>/dev/null || ! observed 1; do
    r="$(probe)"
    asked=$((asked + 1))
    if [ "$r" != refused ]; then passes=$((passes + 1)); when="$when $((SECONDS - start))s:$r"; fi
    [ $((SECONDS - start)) -lt 300 ] || break
    sleep 1
  done
  wait "$pid" || { row "$label: helm upgrade" done "failed: $(head -c 300 "$W/upgrade.log")"; return; }
  seen=$((SECONDS - start))
  measure "$label: seconds until the new generation is observed" "$seen"
  while [ $((SECONDS - start - seen)) -lt 20 ]; do
    r="$(probe)"
    asked=$((asked + 1))
    if [ "$r" != refused ]; then passes=$((passes + 1)); when="$when $((SECONDS - start))s:$r"; fi
    sleep 1
  done
  measure "$label: seconds the certain refusal was asked" "$((SECONDS - start))"
  row "$label: the certain refusal never passes ($asked asked)" "0 passes" "$passes passes${when:+ at$when}"
}
wait_enforced "after install"

# ---- the policy -------------------------------------------------------------------------------------------------------
obj "$W/os-empty.yaml" "$OS_V" Openstack os "profile: identity"
row "plain creates an order with no listed field" allowed "$(try plain create "$W/os-empty.yaml")"
obj "$W/os-xo.yaml" "$OS_V" Openstack os "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    extraObjects:\n      - kind: ConfigMap\n        apiVersion: v1\n        metadata:\n          name: x')"
row "plain (every composition verb) sets componentValues.keystone.extraObjects" denied "$(try plain create "$W/os-xo.yaml")"
row "holder sets componentValues.keystone.extraObjects" allowed "$(try holder create "$W/os-xo.yaml")"
obj "$W/os-img.yaml" "$OS_V" Openstack os "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    images:\n      tags:\n        keystone_api: registry.example/x:1')"
row "plain sets componentValues.keystone.images" denied "$(try plain create "$W/os-img.yaml")"
obj "$W/os-oci.yaml" "$OS_V" Openstack os "$(printf 'profile: identity\nociRepo: oci://registry.example/charts')"
row "plain sets ociRepo" denied "$(try plain create "$W/os-oci.yaml")"
obj "$W/ks-img.yaml" "$KS_V" Keystone ks "$(printf 'images:\n  tags:\n    keystone_api: registry.example/x:1')"
row "plain creates a component object with images" denied "$(try plain create "$W/ks-img.yaml")"
row "the umbrella's controller creates it" allowed "$(try "$SA" create "$W/ks-img.yaml")"
row "an account of the same name in another namespace creates it" denied "$(try "$SA_OTHER" create "$W/ks-img.yaml")"
obj "$W/ot.yaml" "$OT_V" Otherkind ot "$(printf 'extraObjects:\n  - kind: ConfigMap')"
row "a kind outside the list is not matched" allowed "$(try plain create "$W/ot.yaml")"

# The refusal as the user sees it.
full="$(k create --dry-run=server --as plain -f "$W/ks-img.yaml" 2>&1 || true)"
measure "the refusal as kubectl shows it" "$full"
want="Only the platform may set or change images.* (in an Openstack object: spec.componentValues.<component>.images.*; in a component object: spec.images.*). It needs the right to update privilegedfields.approvals.openstack.krateo.io (ClusterRole openstack-privileged-fields)."
case "$full" in *"$want"*) got=yes ;; *) got=no ;; esac
row "the refusal names the field and the right, in full" yes "$got"

# A value of another shape where a path needs a map; below a "*" it passes.
obj "$W/ks-pod-list.yaml" "$KS_V" Keystone ks "$(printf 'pod:\n  - x')"
row "plain sets spec.pod to a list" denied "$(try plain create "$W/ks-pod-list.yaml")"
obj "$W/ks-pod-empty.yaml" "$KS_V" Keystone ks "pod: []"
row "plain sets spec.pod to an empty list" denied "$(try plain create "$W/ks-pod-empty.yaml")"
obj "$W/ks-sw-list.yaml" "$KS_V" Keystone ks "$(printf 'conf:\n  software:\n    - x')"
row "plain sets spec.conf.software to a list (depth 2)" denied "$(try plain create "$W/ks-sw-list.yaml")"
obj "$W/ks-suffix.yaml" "$KS_V" Keystone ks "$(printf 'endpoints:\n  cluster_domain_suffix: cluster.local')"
row "plain sets a string below a '*' (endpoints.cluster_domain_suffix)" allowed "$(try plain create "$W/ks-suffix.yaml")"
# null, "" and [] count as set, at the end of a field and above it; {} passes.
obj "$W/ks-sc-null.yaml" "$KS_V" Keystone ks "$(printf 'pod:\n  security_context: null')"
row "plain sets spec.pod.security_context to null" denied "$(try plain create "$W/ks-sc-null.yaml")"
obj "$W/ks-sc-empty.yaml" "$KS_V" Keystone ks "$(printf 'pod:\n  security_context: ""')"
row "plain sets spec.pod.security_context to \"\"" denied "$(try plain create "$W/ks-sc-empty.yaml")"
obj "$W/ks-sc-map.yaml" "$KS_V" Keystone ks "$(printf 'pod:\n  security_context: {}')"
row "plain sets spec.pod.security_context to {}" allowed "$(try plain create "$W/ks-sc-map.yaml")"
obj "$W/ks-pod-null.yaml" "$KS_V" Keystone ks "$(printf 'pod: null')"
row "plain sets spec.pod to null" denied "$(try plain create "$W/ks-pod-null.yaml")"
obj "$W/os-sc-null.yaml" "$OS_V" Openstack os "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    pod:\n      security_context: null')"
row "plain sets componentValues.keystone.pod.security_context to null" denied "$(try plain create "$W/os-sc-null.yaml")"
obj "$W/os-pod-null.yaml" "$OS_V" Openstack os "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    pod: null')"
row "plain sets componentValues.keystone.pod to null" denied "$(try plain create "$W/os-pod-null.yaml")"
# Whether a null in an order is stored as the order holds it (the API server may prune it): created by the holder.
obj "$W/os-null-kept.yaml" "$OS_V" Openstack os-null "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    pod:\n      security_context: null')"
if k create --as holder -f "$W/os-null-kept.yaml" >/dev/null 2>&1; then
  stored="$(k -n "$NS" get openstack os-null -o jsonpath='{.spec.componentValues.keystone.pod}' 2>&1 || true)"
  measure "a null in componentValues as the API server stores it (spec.componentValues.keystone.pod)" "${stored:-absent}"
  k -n "$NS" delete openstack os-null --wait=false >/dev/null 2>&1 || true
else
  measure "a null in componentValues as the API server stores it" "not measured: the holder's create failed"
fi

# A probe: anyone may set its timing keys, not its other keys.
obj "$W/ks-probe-t.yaml" "$KS_V" Keystone ks "$(printf 'pod:\n  probes:\n    api:\n      api:\n        liveness:\n          params:\n            timeoutSeconds: 5')"
row "plain sets a probe's timeout" allowed "$(try plain create "$W/ks-probe-t.yaml")"
obj "$W/ks-probe-x.yaml" "$KS_V" Keystone ks "$(printf 'pod:\n  probes:\n    api:\n      api:\n        liveness:\n          params:\n            other: 1')"
row "plain sets a probe key other than its timing" denied "$(try plain create "$W/ks-probe-x.yaml")"
obj "$W/ks-a2.yaml" "$KS_V" Keystone ks "$(printf 'conf:\n  software:\n    apache2:\n      a2enmod:\n        - auth_openidc')"
row "plain sets conf.software.apache2.a2enmod" denied "$(try plain create "$W/ks-a2.yaml")"
row "holder sets conf.software.apache2.a2enmod" allowed "$(try holder create "$W/ks-a2.yaml")"

# Updates of an order that holds a listed field, created by the holder.
k create --as holder -f "$W/os-xo.yaml" >/dev/null
rv() { k -n "$NS" get openstack os -o jsonpath='{.metadata.resourceVersion}'; }
upd() { # <file> <spec>
  obj "$1" "$OS_V" Openstack os "$2"
  sed -i.bak "s/^  name: os$/  name: os\n  resourceVersion: \"$(rv)\"/" "$1"
}
# The other field is one no admission rule decides (profile is decided by openstack-compute-tier-guard).
upd "$W/u-same.yaml" "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    pod:\n      replicas:\n        api: 2\n    extraObjects:\n      - kind: ConfigMap\n        apiVersion: v1\n        metadata:\n          name: x')"
row "plain changes another field, the listed one unchanged" allowed "$(try plain replace "$W/u-same.yaml")"
upd "$W/u-changed.yaml" "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    extraObjects:\n      - kind: ConfigMap\n        apiVersion: v1\n        metadata:\n          name: y')"
row "plain changes the listed field" denied "$(try plain replace "$W/u-changed.yaml")"
upd "$W/u-removed.yaml" "profile: identity"
row "plain removes the listed field" allowed "$(try plain replace "$W/u-removed.yaml")"
k -n "$NS" delete openstack os --wait=false >/dev/null

# blueprintContract, the platform's as a whole but for the fields openstackClosedFields leaves open. The orders carry the
# contract of the umbrella's values.yaml, so that they are valid where the cluster serves the umbrella's own schema; a
# value that schema refuses before the policy is asked counts as refused too.
refused() { # refused|allowed|error for a request that the schema or the policy refuses
  local out
  if out="$("$@" 2>&1)"; then echo allowed; return; fi
  case "$out" in
    *"Only the platform may set or change spec."*) echo refused ;;
    *"is invalid:"*) echo x >>"$W/by-schema"; echo refused ;;
    *) echo "error: ${out:0:200}" ;;
  esac
}
contract() { # <file> <name> <python that changes the spec `s` with the contract `c` in it>
  python3 - "$ROOT/blueprints/openstack/chart/values.yaml" "$1" "$OS_V" "$NS" "$2" "$3" <<'EOF'
import sys
import yaml
values, out, version, ns, name, change = sys.argv[1:]
c = yaml.safe_load(open(values))["blueprintContract"]
c.pop("capabilities")
c["blueprint"].pop("description", None)
for item in c["roleMapping"] + c["usage"]["metrics"]:
    item.pop("description", None)
c["sso"]["logout"]["backchannelLogoutUrl"] = "https://horizon.example.com/platform/"
s = {"profile": "identity", "blueprintContract": c}
exec(change)
yaml.safe_dump({"apiVersion": f"composition.krateo.io/{version}", "kind": "Openstack",
                "metadata": {"name": name, "namespace": ns}, "spec": s}, open(out, "w"))
EOF
}
cat <<EOF | k apply -f - >/dev/null
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: pf-smoke-job
  namespace: $NS
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: openstack-privileged-fields
subjects:
  - kind: ServiceAccount
    namespace: $NS
    name: pf-smoke-job
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: pf-smoke-job-orders
  namespace: $NS
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: pf-smoke-every-composition-verb
subjects:
  - kind: ServiceAccount
    namespace: $NS
    name: pf-smoke-job
EOF
JOB="system:serviceaccount:$NS:pf-smoke-job"
contract "$W/bc.yaml" bc ""
row "plain creates an order with the platform's contract" refused "$(refused k create --dry-run=server --as plain -f "$W/bc.yaml")"
row "an account bound to the right in the namespace creates it" allowed "$(try "$JOB" create "$W/bc.yaml")"
row "the umbrella's controller creates it" allowed "$(try "$SA" create "$W/bc.yaml")"
measure "the contract's refusal as kubectl shows it" "$(k create --dry-run=server --as plain -f "$W/bc.yaml" 2>&1 || true)"
for v in null '""' '[]' '"x"'; do
  { printf 'apiVersion: composition.krateo.io/%s\nkind: Openstack\nmetadata:\n  name: bc-empty\n  namespace: %s\nspec:\n' "$OS_V" "$NS"
    printf '  profile: identity\n  blueprintContract:\n    sso: %s\n' "$v"; } > "$W/bc-empty.yaml"
  got="$(refused k create --dry-run=server --as plain -f "$W/bc-empty.yaml")"
  # Where the schema declares the field, the API server drops a null of a new order before the policy sees it: nothing is
  # set then, which is the other good answer. The stored contract says which it was.
  if [ "$v" = null ] && [ "$got" = allowed ]; then
    kept="$(k create --dry-run=server --as plain -f "$W/bc-empty.yaml" -o jsonpath='{.spec.blueprintContract}' 2>&1 || true)"
    measure "blueprintContract.sso null in a new order: the contract as the API server stores it" "${kept:-absent}"
    [ "$kept" = "{}" ] && got=refused
  fi
  row "plain creates an order with blueprintContract.sso $v (null: refused, or dropped with nothing stored)" refused "$got"
done
# One address of the contract alone, its section alone, and the open fields alone.
one='{"spec":{"blueprintContract":{"sso":{"logout":{"backchannelLogoutUrl":"https://horizon.example.com/auth/backchannel-logout/"}}}}}'
three='{"spec":{"blueprintContract":{"ticketing":{"category":"network","subcategory":"change","routing":{"defaultPriority":"high"}}}}}'
patch() { # <identity> <order> <merge patch> [kubectl arguments...]
  local who="$1" name="$2" body="$3"
  shift 3
  k -n "$NS" patch openstack "$name" --type=merge --dry-run=server --as "$who" -p "$body" "$@"
}
obj "$W/bare.yaml" "$OS_V" Openstack bc-bare "profile: identity"
k create --as plain -f "$W/bare.yaml" >/dev/null
row "plain adds one address of the contract to an order without one" refused "$(refused patch plain bc-bare "$one")"
# The schema wants sso whole (deepLink and logout, each with its own fields), so the platform sends the section, not the
# address alone. A definition that wants the contract's other sections too is an older one.
sso='{"spec":{"blueprintContract":{"sso":{"deepLink":{"urlTemplate":"https://console.example.com/x"},"logout":{"mode":"oidc-backchannel","backchannelLogoutUrl":"https://horizon.example.com/auth/backchannel-logout/"}}}}}'
row "plain adds the contract's sso alone to an order without one" refused "$(refused patch plain bc-bare "$sso")"
if patch holder bc-bare "$sso" >/dev/null 2>&1; then
  row "an account bound to the right adds it later" allowed "$(refused patch "$JOB" bc-bare "$sso")"
  row "the umbrella's controller adds it later" allowed "$(refused patch "$SA" bc-bare "$sso")"
  obj "$W/bc-one.yaml" "$OS_V" Openstack bc-one "$(printf 'profile: identity\nblueprintContract:\n  sso:\n    deepLink:\n      urlTemplate: https://console.example.com/x\n    logout:\n      mode: oidc-backchannel\n      backchannelLogoutUrl: https://horizon.example.com/auth/backchannel-logout/')"
  row "plain creates an order with the contract's sso alone" refused "$(refused k create --dry-run=server --as plain -f "$W/bc-one.yaml")"
  row "an account bound to the right creates it" allowed "$(try "$JOB" create "$W/bc-one.yaml")"
  k create --as "$JOB" -f "$W/bc-one.yaml" >/dev/null
  row "plain sets the three open fields beside that address" allowed "$(refused patch plain bc-one "$three")"
  row "plain changes that address" refused "$(refused patch plain bc-one '{"spec":{"blueprintContract":{"sso":{"logout":{"backchannelLogoutUrl":"https://other.example.com/"}}}}}')"
  row "plain removes the contract that holds it (null in a merge patch)" refused "$(refused patch plain bc-one '{"spec":{"blueprintContract":null}}')"
else
  out="$(patch holder bc-bare "$sso" 2>&1 || true)"
  absent "the contract's sso alone, sent by the holder" "${out:0:900}"
fi
if patch holder bc-bare "$three" >/dev/null 2>&1; then
  row "plain adds the three open fields alone" allowed "$(refused patch plain bc-bare "$three")"
  row "plain adds the category alone" allowed "$(refused patch plain bc-bare '{"spec":{"blueprintContract":{"ticketing":{"category":"network"}}}}')"
  obj "$W/bc-three.yaml" "$OS_V" Openstack bc-three "$(printf 'profile: identity\nblueprintContract:\n  ticketing:\n    category: network')"
  row "plain creates an order with the category alone" allowed "$(refused k create --as plain -f "$W/bc-three.yaml")"
  measure "that order's contract as the API server stores it" "$(k -n "$NS" get openstack bc-three -o jsonpath='{.spec.blueprintContract}' 2>&1 || true)"
  row "plain sets the other open fields later" allowed "$(refused patch plain bc-three "$three")"
  row "plain adds a section of the platform to it" refused "$(refused patch plain bc-three '{"spec":{"blueprintContract":{"tagging":{"native":true}}}}')"
  row "plain adds the help desk queue to it" refused "$(refused patch plain bc-three '{"spec":{"blueprintContract":{"ticketing":{"routing":{"queue":"other"}}}}}')"
else
  absent "the three open fields alone, sent by the holder" "$(patch holder bc-bare "$three" 2>&1 || true)"
fi
# console.horizonUrl is the platform's, the rest of console is open. A schema that does not have the field drops it.
hz='{"spec":{"console":{"horizonUrl":"https://horizon.example.test"}}}'
kept="$(patch holder bc-bare "$hz" -o jsonpath='{.spec.console.horizonUrl}' 2>&1 || true)"
measure "console.horizonUrl sent by the holder, as the API server stores it" "${kept:-dropped}"
if [ "$kept" = https://horizon.example.test ]; then
  row "plain adds console.horizonUrl" refused "$(refused patch plain bc-bare "$hz")"
  row "an account bound to the right adds it" allowed "$(refused patch "$JOB" bc-bare "$hz")"
  row "plain sets console.url and console.label" allowed "$(refused patch plain bc-bare '{"spec":{"console":{"url":"https://c.example.test/","label":"Open"}}}')"
  obj "$W/hz.yaml" "$OS_V" Openstack bc-hz "$(printf 'profile: identity\nconsole:\n  horizonUrl: https://horizon.example.test')"
  row "plain creates an order with console.horizonUrl" refused "$(refused k create --dry-run=server --as plain -f "$W/hz.yaml")"
  row "an account bound to the right creates it" allowed "$(refused k create --as "$JOB" -f "$W/hz.yaml")"
  row "held already: plain sets console.url beside it" allowed "$(refused patch plain bc-hz '{"spec":{"console":{"url":"https://c.example.test/"}}}')"
  row "held already: plain changes another field" allowed "$(refused patch plain bc-hz '{"spec":{"enabled":["keystone"]}}')"
  for v in null '""' '"https://other.example.test"'; do
    row "held already: plain sets console.horizonUrl to $v" refused "$(refused patch plain bc-hz "{\"spec\":{\"console\":{\"horizonUrl\":$v}}}")"
  done
  row "held already: plain sets console to null" refused "$(refused patch plain bc-hz '{"spec":{"console":null}}')"
  # Server-side apply: admission sees the merged object, so what the request leaves out counts as it does elsewhere.
  ssa() { # <identity> <file>
    refused k apply --server-side --force-conflicts --field-manager=pf-smoke --dry-run=server --as "$1" -f "$2"
  }
  obj "$W/ssa.yaml" "$OS_V" Openstack bc-ssa "$(printf 'profile: identity\nconsole:\n  horizonUrl: https://horizon.example.test')"
  obj "$W/ssa-other.yaml" "$OS_V" Openstack bc-ssa "$(printf 'profile: identity\nconsole:\n  horizonUrl: https://other.example.test')"
  obj "$W/ssa-url.yaml" "$OS_V" Openstack bc-ssa "$(printf 'profile: identity\nconsole:\n  horizonUrl: https://horizon.example.test\n  url: https://c.example.test/')"
  obj "$W/ssa-gone.yaml" "$OS_V" Openstack bc-ssa "$(printf 'profile: identity\nconsole:\n  url: https://c.example.test/')"
  row "server-side apply: plain creates an order with console.horizonUrl" refused "$(ssa plain "$W/ssa.yaml")"
  row "server-side apply: plain creates an order with console.url" allowed "$(ssa plain "$W/ssa-gone.yaml")"
  row "server-side apply: an account bound to the right creates it" allowed \
    "$(refused k apply --server-side --field-manager=pf-smoke --as "$JOB" -f "$W/ssa.yaml")"
  row "server-side apply, held already: plain adds console.url" allowed "$(ssa plain "$W/ssa-url.yaml")"
  row "server-side apply, held already: plain changes console.horizonUrl" refused "$(ssa plain "$W/ssa-other.yaml")"
  row "server-side apply, held already: plain leaves it out, as the same field manager" refused "$(ssa plain "$W/ssa-gone.yaml")"
  row "server-side apply, held already: the account bound to the right leaves it out" allowed "$(ssa "$JOB" "$W/ssa-gone.yaml")"
else
  absent "console.horizonUrl" "$kept"
fi
# console: null is an empty console. The order is created for real, so that the null is the stored value.
obj "$W/cn.yaml" "$OS_V" Openstack bc-null "$(printf 'profile: identity\nconsole: null')"
row "plain creates an order with console null" allowed "$(refused k create --as plain -f "$W/cn.yaml")"
measure "that order's spec as the API server stores it" "$(k -n "$NS" get openstack bc-null -o jsonpath='{.spec}' 2>&1 || true)"
row "console null: plain changes another field" allowed "$(refused patch plain bc-null '{"spec":{"enabled":["keystone"]}}')"
row "console null: plain sets console.url" allowed "$(refused patch plain bc-null '{"spec":{"console":{"url":"https://c.example.test/"}}}')"
row "console null: plain sets {}" allowed "$(refused patch plain bc-null '{"spec":{"console":{}}}')"
if [ "$kept" = https://horizon.example.test ]; then
  row "console null: plain sets console.horizonUrl" refused "$(refused patch plain bc-null "$hz")"
  row "console null: an account bound to the right sets it" allowed "$(refused patch "$JOB" bc-null "$hz")"
fi
# accessEndLimitSeconds, a closed part that is one value: the platform's as well, and so is removing it.
al='{"spec":{"accessEndLimitSeconds":90000}}'
kept="$(patch holder bc-bare "$al" -o jsonpath='{.spec.accessEndLimitSeconds}' 2>&1 || true)"
measure "accessEndLimitSeconds sent by the holder, as the API server stores it" "${kept:-dropped}"
if [ "$kept" = 90000 ]; then
  row "plain adds accessEndLimitSeconds" refused "$(refused patch plain bc-bare "$al")"
  obj "$W/al.yaml" "$OS_V" Openstack bc-al "$(printf 'profile: identity\naccessEndLimitSeconds: 90000')"
  row "an account bound to the right creates an order with it" allowed "$(refused k create --as "$JOB" -f "$W/al.yaml")"
  row "held already: plain changes another field beside it" allowed "$(refused patch plain bc-al '{"spec":{"enabled":["keystone"]}}')"
  row "held already: plain raises it" refused "$(refused patch plain bc-al '{"spec":{"accessEndLimitSeconds":90001}}')"
  row "held already: plain removes it" refused "$(refused patch plain bc-al '{"spec":{"accessEndLimitSeconds":null}}')"
  row "held already: an account bound to the right removes it" allowed "$(refused patch "$JOB" bc-al '{"spec":{"accessEndLimitSeconds":null}}')"
else
  absent "accessEndLimitSeconds" "$kept"
fi
# An order that holds the platform's contract already.
k create --as holder -f "$W/bc.yaml" >/dev/null
bc() { refused patch plain bc "{\"spec\":{\"blueprintContract\":$1}}"; }
row "held already: plain changes another field" allowed "$(refused patch plain bc '{"spec":{"enabled":["keystone","horizon"]}}')"
row "held already: plain changes labels and annotations" allowed "$(refused patch plain bc '{"metadata":{"labels":{"a":"b"},"annotations":{"c":"d"}}}')"
row "held already: plain sets a finalizer" allowed "$(refused patch plain bc '{"metadata":{"finalizers":["smoke.example.com/x"]}}')"
row "held already: plain changes the three open fields" allowed "$(refused patch plain bc "$three")"
row "held already: plain changes ticketing.routing.queue" refused "$(bc '{"ticketing":{"routing":{"queue":"other"}}}')"
for section in version blueprint identity roleMapping sso usage health tagging; do
  row "held already: plain removes $section (null in a merge patch)" refused "$(bc "{\"$section\":null}")"
  row "held already: plain sets $section to []" refused "$(bc "{\"$section\":[]}")"
  row "held already: plain sets $section to \"\"" refused "$(bc "{\"$section\":\"\"}")"
done
row "held already: plain removes the contract (null in a merge patch)" refused "$(bc null)"
for change in 's["blueprintContract"] = {"ticketing": c["ticketing"]}' 'c["sso"] = {"deepLink": c["sso"]["deepLink"], "logout": {"mode": "oidc-backchannel", "backchannelLogoutUrl": "https://other.example.com/"}}' \
  'c["usage"]["interval"] = "9m"' 'c["roleMapping"] = c["roleMapping"][:1]' 'c["tagging"]["remediation"] = True' 'c["health"]["interval"] = "9m"' 'c["identity"]["keycloak"]["client"]["clientId"] = "other"' \
  'c["blueprint"]["owner"] = "other"'; do
  contract "$W/bc-put.yaml" bc "$change"
  row "held already: plain replaces the order with $change" refused "$(refused k replace --dry-run=server --as plain -f "$W/bc-put.yaml")"
done
contract "$W/bc-put.yaml" bc 's["enabled"] = ["keystone"]'
row "held already: plain replaces the order, the contract as it is" allowed "$(refused k replace --dry-run=server --as plain -f "$W/bc-put.yaml")"
row "held already: the holder changes it" allowed "$(refused patch holder bc '{"spec":{"blueprintContract":{"usage":{"interval":"9m"}}}}')"
row "held already: the umbrella's controller changes it" allowed "$(refused patch "$SA" bc '{"spec":{"blueprintContract":{"usage":{"interval":"9m"}}}}')"
row "held already: an account of the controller's name in another namespace changes it" refused "$(refused patch "$SA_OTHER" bc '{"spec":{"blueprintContract":{"usage":{"interval":"9m"}}}}')"
k -n "$NS" delete openstack bc bc-bare bc-one bc-three bc-hz bc-ssa bc-null bc-al --ignore-not-found --wait=false >/dev/null

measure "rows above that the definition's own schema refused before the policy was asked" \
  "$(wc -l <"$W/by-schema" 2>/dev/null | tr -d ' ' || true)"

for f in "$ROOT"/hack/fixtures/privileged-fields/*.yaml; do
  b="$(basename "$f" .yaml)"
  obj "$W/mp-$b.yaml" "$OS_V" Openstack "mp-${b//./-}" "$(grep -v '^#' "$f")"
  row "must-pass $b without the right" denied "$(try plain create "$W/mp-$b.yaml")"
  start="$(date +%s%N)"
  row "must-pass $b with the right" allowed "$(try holder create "$W/mp-$b.yaml")"
  measure "must-pass $b: admission and dry run, ms" "$(( ($(date +%s%N) - start) / 1000000 ))"
done

# Both sides of a version change: the next version's controller is bound beside the running one, by exact name.
helm --kube-context "$CTX" upgrade pf-smoke-caps "$W/caps" --wait --set-json 'privilegedFields.controller.versions=["0.0.1-next"]' >/dev/null
wait_enforced "after an upgrade"
row "a version change binds both controllers" "krateo-system/$CONTROLLER krateo-system/openstacks-v0-0-1-next" \
  "$(k get clusterrolebinding openstack-privileged-fields-controller -o jsonpath='{range .subjects[*]}{.namespace}/{.name} {end}' | sed 's/ $//')"
helm --kube-context "$CTX" upgrade pf-smoke-caps "$W/caps" --wait --reset-values >/dev/null
wait_enforced "after going back"
# An update that changes the policy itself (one more field, then back): no gap while the API server takes it up.
extra="$(helm show values "$W/caps" | python3 -c 'import json, sys, yaml
f = yaml.safe_load(sys.stdin)["privilegedFields"]["openstackFields"]
print(json.dumps(f + ["pfSmokeExtra"]))')"
during_update "an update that adds a field to the policy" --set-json "privilegedFields.openstackFields=$extra"
during_update "an update back to the chart's values" --reset-values
wait_enforced "after the policy's updates"

# ---- the render-time check's opt-in -----------------------------------------------------------------------------------
cp -R "$ROOT/blueprints/memcached/chart" "$W/memcached"
sed -i.bak "s/CHART_VERSION/$VERSION/" "$W/memcached/Chart.yaml"
mkdir -p "$W/memcached/charts" && cp -R "$ROOT/charts/helm-toolkit" "$W/memcached/charts/"
printf 'extraObjects:\n  - apiVersion: v1\n    kind: ConfigMap\n    metadata:\n      name: x\n' > "$W/xo-values.yaml"
printf 'images:\n  tags:\n    memcached: registry.example/x/memcached:1\n' > "$W/img-values.yaml"
render() { # allowed|refused|error for helm template against the cluster (lookup reads it)
  local out
  if out="$(helm --kube-context "$CTX" template t "$W/memcached" -n "$NS" --dry-run=server "$@" 2>&1)"; then echo allowed; return; fi
  case "$out" in *"Only the platform may set"*) echo refused ;; *forbidden*|*Forbidden*) echo forbidden ;; *) echo "error: ${out:0:200}" ;; esac
}
row "render: extraObjects without the platform's ConfigMap" refused "$(render -f "$W/xo-values.yaml")"
k -n krateo-system create configmap openstack-platform-limits --from-literal=fields=extraObjects >/dev/null
row "render: extraObjects allowed by the platform's ConfigMap" allowed "$(render -f "$W/xo-values.yaml")"
row "render: an image of another repository, not allowed" refused "$(render -f "$W/img-values.yaml")"
k -n krateo-system create configmap openstack-platform-limits --from-literal=fields=extraObjects \
  --from-literal=registries=registry.example/ --dry-run=client -o yaml | k apply -f - >/dev/null
row "render: the image's repository allowed by the platform's ConfigMap" allowed "$(render -f "$W/img-values.yaml")"
row "render: an identity that may not read the ConfigMap" forbidden "$(render --kube-as-user plain -f "$W/xo-values.yaml")"
k -n krateo-system create configmap openstack-platform-limits --from-literal=fields=pod.mounts.hostPath \
  --dry-run=client -o yaml | k apply -f - >/dev/null
row "render: a ConfigMap that allows another field" refused "$(render -f "$W/xo-values.yaml")"

# The umbrella: a field an order may not set, refused at render, allowed by its name in brackets.
cp -R "$ROOT/blueprints/openstack/chart" "$W/umbrella"
sed -i.bak "s/CHART_VERSION/$VERSION/" "$W/umbrella/Chart.yaml" "$W/umbrella/values.yaml"
printf 'componentValues:\n  keystone:\n    pod:\n      useHostNetwork:\n        api: true\n' > "$W/hn-values.yaml"
urender() {
  local out
  if out="$(helm --kube-context "$CTX" template t "$W/umbrella" -n "$NS" --dry-run=server "$@" 2>&1)"; then echo allowed; return; fi
  case "$out" in *"Only the platform may set"*) echo refused ;; *) echo "error: ${out:0:200}" ;; esac
}
row "render: the umbrella refuses componentValues.keystone.pod.useHostNetwork" refused "$(urender -f "$W/hn-values.yaml")"
out="$(helm --kube-context "$CTX" template t "$W/umbrella" -n "$NS" --dry-run=server -f "$W/hn-values.yaml" 2>&1 || true)"
measure "the umbrella's refusal as helm shows it" "$(grep -o -m1 'Only the platform may set.*' <<<"$out" || true)"
k -n krateo-system create configmap openstack-platform-limits --from-literal=fields=pod.useHostNetwork \
  --dry-run=client -o yaml | k apply -f - >/dev/null
# Past the check, the umbrella renders on: where core-provider runs, it requires External Secrets Operator's kinds.
# Where they are not served, this run serves stand-ins for the render (and removes them at the end).
for crd in ExternalSecret:externalsecrets:external-secrets.io SecretStore:secretstores:external-secrets.io \
           Password:passwords:generators.external-secrets.io SSHKey:sshkeys:generators.external-secrets.io; do
  IFS=: read -r kind plural group <<<"$crd"
  stub_crd "$kind" "$plural" "$group"
done
# The umbrella's node-label check (templates/compositions.yaml) wants the labels the selected components schedule on,
# which no node of this cluster carries: label the nodes as its message says, for this case only, and remove the labels
# after. A render that fails for another reason labels nothing and the row shows its error.
# Only from a refusal: a render that succeeds holds the same words in a ConfigMap.
hn_labels=""
if ! hn_out="$(helm --kube-context "$CTX" template t "$W/umbrella" -n "$NS" --dry-run=server -f "$W/hn-values.yaml" 2>&1)"; then
  hn_labels="$(awk '/kubectl label --overwrite nodes --all /{sub(/.*kubectl label --overwrite nodes --all /, ""); print; exit}' \
    <<<"$hn_out")"
fi
for l in $hn_labels; do k label --overwrite nodes --all "$l" >/dev/null; done
measure "the node labels the umbrella's check asked for" "${hn_labels:-none}"
row "render: the umbrella with pod.useHostNetwork allowed by the platform's ConfigMap" allowed "$(urender -f "$W/hn-values.yaml")"
for l in $hn_labels; do k label nodes --all "${l%%=*}-" >/dev/null; done

# Through core-provider, where it serves the umbrella: the order's status when its render is refused. The holder passes
# admission; the render refuses. Only measured: core-provider shows a chart's message only for a chart it is told to.
if k get crd compositiondefinitions.core.krateo.io >/dev/null 2>&1 && [ "$(apiv openstacks)" != v1 ]; then
  k -n krateo-system delete configmap openstack-platform-limits --ignore-not-found >/dev/null
  obj "$W/os-hn.yaml" "$OS_V" Openstack os-hn "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    pod:\n      useHostNetwork:\n        api: true')"
  k create --as holder -f "$W/os-hn.yaml" >/dev/null
  msg=""
  for _ in $(seq 1 30); do
    msg="$(k -n "$NS" get openstack os-hn -o jsonpath='{range .status.conditions[*]}{.type}={.status}: {.message}{"\n"}{end}' 2>/dev/null || true)"
    case "$msg" in *"Only the platform may set"*|*False*) break ;; esac
    sleep 10
  done
  measure "the umbrella's refusal as the order's status shows it (core-provider)" "${msg:-no condition after 300 s}"
  k -n "$NS" delete openstack os-hn --wait=false >/dev/null 2>&1 || true
  # Whether a null in componentValues reaches the component object: the platform allows the field, the holder orders.
  k -n krateo-system create configmap openstack-platform-limits --from-literal=fields=pod.security_context >/dev/null
  obj "$W/os-null.yaml" "$OS_V" Openstack os-null "$(printf 'profile: identity\ncomponentValues:\n  keystone:\n    pod:\n      security_context: null')"
  k create --as holder -f "$W/os-null.yaml" >/dev/null
  ks=""
  for _ in $(seq 1 30); do
    ks="$(k -n "$NS" get keystones -o json 2>/dev/null || true)"
    ks="$(grep -o -m1 '"security_context": *[^,}]*' <<<"$ks" || true)"
    [ -n "$(k -n "$NS" get keystones -o name 2>/dev/null)" ] && break
    sleep 10
  done
  if [ -n "$(k -n "$NS" get keystones -o name 2>/dev/null)" ]; then
    measure "a null in componentValues as the component object holds it (core-provider)" "${ks:-key absent}"
  else
    measure "a null in componentValues as the component object holds it (core-provider)" "no component object after 300 s"
  fi
  k -n "$NS" delete openstack os-null --wait=false >/dev/null 2>&1 || true
  k -n krateo-system delete configmap openstack-platform-limits --ignore-not-found >/dev/null
else
  measure "the umbrella's refusal through core-provider" "not measured: core-provider does not serve the umbrella here"
fi

# Whether keys the umbrella's schema does not declare are kept in an order (credentials, components: written as they
# are by the umbrella's templates). Through the Openstack CRD exactly as core-provider generates it from the schema
# (hack/umbrella-crd-size: the same generator, at the core-provider release it names), served in a group of this
# run's own so that nothing else matches it; a server-side dry run, read back.
if ! command -v go >/dev/null 2>&1; then
  row "the pruning measurement can generate the umbrella's CRD" "go installed" "go not found"
# GOTOOLCHAIN=local: a go older than go.mod asks for fails here with go's own message, without a download.
elif ! (cd "$ROOT/hack/umbrella-crd-size" && GOTOOLCHAIN=local go run . -emit "$W/umbrella-crd.yaml" \
          -group pfsmoke.krateo.io "$ROOT/blueprints/openstack/chart/values.schema.json") >"$W/crdgen.log" 2>&1; then
  row "the pruning measurement can generate the umbrella's CRD" generated \
    "failed with $(GOTOOLCHAIN=local go env GOVERSION 2>/dev/null || echo 'an unknown go'): $(tail -c 300 "$W/crdgen.log")"
else
  k apply -f "$W/umbrella-crd.yaml" >/dev/null
  stubbed="$stubbed openstacks.pfsmoke.krateo.io"
  k wait --for condition=Established crd/openstacks.pfsmoke.krateo.io --timeout=60s >/dev/null
  pv="$(k get crd openstacks.pfsmoke.krateo.io -o jsonpath='{.spec.versions[?(@.storage==true)].name}')"
  printf 'apiVersion: pfsmoke.krateo.io/%s\nkind: Openstack\nmetadata:\n  name: os-undeclared\n  namespace: %s\nspec:\n  profile: identity\n  credentials:\n    store: x\n  components:\n    - name: x\n  componentValues:\n    keystone:\n      pod:\n        security_context: null\n' \
    "$pv" "$NS" > "$W/os-undeclared.yaml"
  kept="$(k create --dry-run=server -f "$W/os-undeclared.yaml" -o jsonpath='{.spec.credentials}{"|"}{.spec.components}{"|"}{.spec.componentValues.keystone.pod}' 2>&1 || true)"
  measure "spec.credentials|spec.components|spec.componentValues.keystone.pod of an order as the API server keeps them (core-provider's CRD, kubectl's strict field check)" "${kept:-nothing}"
  # a client without kubectl's strict field check (for example a controller) gets what the API server prunes
  kept="$(k create --dry-run=server --validate=false -f "$W/os-undeclared.yaml" -o jsonpath='{.spec.credentials}{"|"}{.spec.components}{"|"}{.spec.componentValues.keystone.pod}' 2>&1 || true)"
  measure "spec.credentials|spec.components|spec.componentValues.keystone.pod of an order as the API server keeps them (core-provider's CRD, no field check)" "${kept:-nothing}"
  # A merge patch that adds an open field of the contract, and Horizon's address, to an order without a contract: accepted,
  # and nothing else differs but the default the schema fills in beside the first. Compared leaf by leaf on the whole spec.
  printf 'apiVersion: pfsmoke.krateo.io/%s\nkind: Openstack\nmetadata:\n  name: os-one\n  namespace: %s\nspec:\n  profile: identity\n' "$pv" "$NS" > "$W/os-one.yaml"
  k create -f "$W/os-one.yaml" >/dev/null
  k -n "$NS" get openstacks.pfsmoke.krateo.io os-one -o json > "$W/one-before.json"
  out="$(k -n "$NS" patch openstacks.pfsmoke.krateo.io os-one --type=merge \
    -p '{"spec":{"blueprintContract":{"ticketing":{"category":"network","routing":{}}},"console":{"horizonUrl":"https://horizon.example.test"}}}' 2>&1)" \
    && got=accepted || got="refused: ${out:0:300}"
  row "core-provider's CRD: a merge patch adds the category and Horizon's address to an order without a contract" accepted "$got"
  k -n "$NS" get openstacks.pfsmoke.krateo.io os-one -o json > "$W/one-after.json"
  got="$(python3 - "$W/one-before.json" "$W/one-after.json" <<'EOF'
import json
import sys


def leaves(x, path=""):
    if isinstance(x, dict) and x:
        return {k: v for a, b in x.items() for k, v in leaves(b, f"{path}.{a}").items()}
    return {path: json.dumps(x)}


a, b = (leaves(json.load(open(f))["spec"]) for f in sys.argv[1:])
print(" ".join(k for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)) or "nothing")
EOF
)"
  row "core-provider's CRD: that is all that differs in the order's spec" \
    ".blueprintContract.ticketing.category .blueprintContract.ticketing.routing.defaultPriority .console.horizonUrl" "$got"
fi

k delete clusterrolebinding pf-smoke-every-composition-verb pf-smoke-holder --ignore-not-found >/dev/null
k delete clusterrole pf-smoke-every-composition-verb --ignore-not-found >/dev/null
echo
if [ "$bad" -ne 0 ]; then echo "FAIL: $bad of $rows"; exit 1; fi
echo "OK: $rows cases"
