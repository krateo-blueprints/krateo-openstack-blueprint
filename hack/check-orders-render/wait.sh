#!/usr/bin/env bash
# Wait for one run's Job, fetch its result from the container and print it. Only the result of this run counts: the
# Job's name carries the run id, and the result's first line must name the run, the charts' version and the bundle's
# sha256. A Job that gives no such result is "not measured", never an order that renders: a failed image pull (the Job
# is then deleted, so that the cluster does not go on pulling), a container that cannot start, a passed deadline, a Job
# that is not there. ../check-orders-render.sh calls it and keeps what it prints in a file.
#
# usage: wait.sh --context <kube context> --run-id <id> --version <charts' version> --bundle-sha256 <hex>
#                [--timeout-seconds 3900]
# A result job.sh marks "INCOMPLETE: not every order was measured" is printed with that line first and no line of an
# order.
# Exit: 0 when every order was measured (whatever was found), 2 otherwise.
set -euo pipefail
ctx=""; id=""; version=""; sha=""; limit=3900; poll=${CHECK_ORDERS_POLL_SECONDS:-5}
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || { echo "wait.sh: $1 needs a value" >&2; exit 2; }
  case "$1" in
    --context) ctx=$2 ;;
    --run-id) id=$2 ;;
    --version) version=$2 ;;
    --bundle-sha256) sha=$2 ;;
    --timeout-seconds) limit=$2 ;;
    *) echo "wait.sh: unknown argument $1" >&2; exit 2 ;;
  esac; shift 2
done
[ -n "$ctx" ] && [ -n "$id" ] && [ -n "$version" ] && [ -n "$sha" ] \
  || { echo "wait.sh: --context, --run-id, --version and --bundle-sha256 are required" >&2; exit 2; }
name=check-orders-render-$id
k() { kubectl --context "$ctx" -n "$name" "$@"; }
in_job() { k exec "job/$name" -c check -- "$@" 2> /dev/null; }
none() { echo "not measured: $1; no order was checked"; exit 2; }
sha256() { if command -v sha256sum > /dev/null; then sha256sum; else shasum -a 256; fi | cut -d' ' -f1; }

start=$SECONDS; errors=0; broken=0; result=""
while :; do
  if job=$(k get job "$name" --ignore-not-found \
      -o jsonpath='job {range .status.conditions[?(@.status=="True")]}{.type}={.reason} {end}' 2> /dev/null); then
    errors=0
    [ -n "$job" ] || none "there is no Job $name"
  else
    errors=$((errors + 1)); job=""
    [ "$errors" -lt 12 ] || none "the Job cannot be read"
  fi
  case "$job" in *" Complete="*|*" Failed="*)
    reason=${job#*=}; none "the Job ended before its result was fetched (${reason%% *})" ;;
  esac
  # The container and the reason of the first one that cannot start.
  waiting=$(k get pod -l "job-name=$name" -o jsonpath='{range .items[*].status.initContainerStatuses[*]}{.name} {.state.waiting.reason}{"\n"}{end}{range .items[*].status.containerStatuses[*]}{.name} {.state.waiting.reason}{"\n"}{end}' 2> /dev/null \
    | awk '$2 ~ /^(ErrImagePull|ImagePullBackOff|InvalidImageName|ErrImageNeverPull|ImageInspectError|RegistryUnavailable|CreateContainerConfigError|CreateContainerError|RunContainerError)$/ && !n++') || waiting=""
  if [ -n "$waiting" ]; then
    k delete job "$name" --ignore-not-found > /dev/null 2>&1 || echo "wait.sh: the Job could not be deleted" >&2
    none "container ${waiting% *} cannot start (${waiting#* }) and the Job was deleted"
  fi
  if ended=$(in_job cat /work/result/exit) && [ -n "$ended" ]; then
    # A stream that broke off must not read as a shorter result.
    result=$(in_job cat /work/result/output) || result=""
    if [ -n "$result" ] && [ "$(printf '%s\n' "$result" | sha256)" = "${ended#* }" ]; then break; fi
    broken=$((broken + 1))
    [ "$broken" -lt 12 ] || none "the result cannot be read whole"
  fi
  [ $((SECONDS - start)) -lt "$limit" ] || none "the Job did not finish in $limit s"
  sleep "$poll"
done
in_job touch /work/result/fetched || true     # the container ends; if not, the Job's deletion ends it

rc=${ended%% *}
first=${result%%$'\n'*}
# job.sh says that the result is not whole: nothing about an order is taken from it, whatever it holds.
incomplete="INCOMPLETE: not every order was measured"
if [ "$first" = "$incomplete" ]; then
  printf '%s\n' "$incomplete"
  printf '%s\n' "$result" | awk -v head="check-orders-render: run $id; charts $version; bundle sha256 $sha; " \
    'index($0, head) == 1 || /^tool error: /'
  exit 2
fi
case "$first" in
  "check-orders-render: run $id; charts $version; bundle sha256 $sha; "*) ;;
  *) # A run that stopped before its first line says why itself; any other text is not this run's result.
     case "$rc $first" in
       "2 not measured: "*|"2 tool error: "*) ;;
       *) none "the result is not that of run $id, charts $version, this bundle" ;;
     esac ;;
esac
printf '%s\n' "$result"
[ "$rc" = 0 ] || exit 2
