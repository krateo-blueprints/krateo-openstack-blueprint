#!/usr/bin/env bash
# What the Job's container runs: the check, with its result kept in this container's memory-backed work directory. The
# result names namespaces and orders, so it never goes to the container's log, which a cluster may collect: wait.sh
# reads it with kubectl exec, says so, and then the container ends.
#
# usage: job.sh --run-id <id> <arguments of check_orders_render.py>, with CHECK_ORDERS_WORKDIR set to that directory.
# Below it: result/output (the lines), result/exit ("<exit code> <sha256 of output>"), and result/fetched, which
# wait.sh creates. It waits CHECK_ORDERS_HOLD_SECONDS for that (default 900; 0: not at all).
# A result that is not whole (cut off for want of space or memory, or by an error of the check) is replaced: it starts
# with "INCOMPLETE: not every order was measured", keeps the first line and keeps no line of an order.
# Exit: the check's (0 every order measured, 2 otherwise); 2 for such a result and when nobody fetched the result.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
trap 'exit 143' TERM                          # process 1 ignores a signal it does not handle
work=${CHECK_ORDERS_WORKDIR:-}; hold=${CHECK_ORDERS_HOLD_SECONDS:-900}
[ -n "$work" ] && [ -d "$work" ] || { echo "tool error: CHECK_ORDERS_WORKDIR is not a directory"; exit 2; }
run=$(mktemp -d "$work/run.XXXXXX"); res=$work/result
mkdir -m 700 "$res" "$run/home" "$run/tmp" "$run/py"
export HOME="$run/home" TMPDIR="$run/tmp" HELM_CACHE_HOME="$run/home/cache" HELM_CONFIG_HOME="$run/home/config" \
  HELM_DATA_HOME="$run/home/data" KUBECACHEDIR="$run/home/kube-cache" PYTHONDONTWRITEBYTECODE=1
rc=0
python3 -I -B "$here/check_orders_render.py" --workdir "$run/py" "$@" > "$res/output" 2> "$run/errors" &
wait $! || rc=$?
stderr=""
[ ! -s "$run/errors" ] || stderr=1           # its text can quote an argument or data
rm -rf -- "$run"                              # first: the disk may be full, and what follows needs a little of it
# Whole: nothing on stderr, no error of a kind the check did not foresee, and the last line, with its newline, is one
# the check ends with. Anything else may have lost lines, so no line of any order is kept: an order whose lines stop in
# the middle would read as one that renders.
whole=""
if [ -z "$stderr" ] && [ -z "$(tail -c 1 "$res/output")" ] && ! grep -q -E '^tool error: [A-Za-z_]+$' "$res/output"; then
  case "$rc $(tail -n 1 "$res/output")" in
    0\ summary:\ *|2\ summary:\ *|"2 not measured: every order (they could not be listed)") whole=1 ;;
  esac
fi
if [ -z "$whole" ]; then
  first=""; IFS= read -r first < "$res/output" || first=""     # a first line without its newline is not kept
  case "$first" in "check-orders-render: run "*) ;; *) first="" ;; esac
  said="tool error: the check ended early or its result is not whole (exit $rc); no order of this result counts as measured"
  { echo "INCOMPLETE: not every order was measured" &&
    { [ -z "$first" ] || printf '%s\n' "$first"; } &&
    { [ -z "$stderr" ] || echo "tool error: the check wrote to stderr (withheld)"; } &&
    echo "$said"; } > "$res/output"
  rc=2
fi
sum=$(sha256sum "$res/output")
printf '%s %s\n' "$rc" "${sum%% *}" > "$res/exit.part"; mv "$res/exit.part" "$res/exit"
echo "check-orders-render: ended with exit $rc; the result is in the container, not in this log"
[ "$hold" -gt 0 ] || exit "$rc"
end=$((SECONDS + hold))
while [ ! -e "$res/fetched" ]; do
  [ "$SECONDS" -lt "$end" ] || { echo "check-orders-render: nobody fetched the result in $hold s"; exit 2; }
  sleep 1 & wait $! || true
done
exit "$rc"
