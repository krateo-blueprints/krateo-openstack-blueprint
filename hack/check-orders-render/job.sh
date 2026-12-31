#!/usr/bin/env bash
# What the Job's container runs: the check, with its result kept in this container's memory-backed work directory. The
# result names namespaces and orders, so it never goes to the container's log, which a cluster may collect: wait.sh
# reads it with kubectl exec, says so, and then the container ends.
#
# usage: job.sh --run-id <id> <arguments of check_orders_render.py>, with CHECK_ORDERS_WORKDIR set to that directory.
# Below it: result/output (the lines), result/exit ("<exit code> <sha256 of output>"), and result/fetched, which
# wait.sh creates. It waits CHECK_ORDERS_HOLD_SECONDS for that (default 900; 0: not at all).
# Exit: the check's (0 every order measured, 2 otherwise); 2 when nobody fetched the result.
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
if [ -s "$run/errors" ]; then                 # its text can quote an argument or data
  echo "tool error: the check wrote to stderr (withheld)" >> "$res/output"; rc=2
fi
rm -rf -- "$run"                              # first: the disk may be full, and what follows needs a little of it
# Whatever ended the check early (no space, no memory) can have cut its lines off: then it says so, last.
case "$rc $(tail -n 1 "$res/output")" in
  0\ summary:\ *|2\ summary:\ *|2\ not\ measured:\ *|2\ tool\ error:\ *) ;;
  *) [ -z "$(tail -c 1 "$res/output")" ] || echo >> "$res/output"
     echo "tool error: the check ended early (exit $rc); an order without a line above is not measured" >> "$res/output"; rc=2 ;;
esac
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
