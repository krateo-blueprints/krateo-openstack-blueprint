#!/bin/bash

{{/*
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

   http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/}}

set -e

# krateo (upstream divergence neutron-621-ovs-agent-hang): on OpenStack 2026.1 the agent's loop can hang for good when
# it loses its connection to Open vSwitch, while the agent still answers RPC and reports itself alive. Three checks, each
# at its own pace:
#   1. every time: the agent's own marker flow (neutron's CANARY_TABLE) is in br-int. After a restart of Open vSwitch the
#      flows are gone and this node's machines have no network until the agent writes them again. The agent writes this
#      one first at its start and first after a restart of Open vSwitch, before any RPC, so RabbitMQ or neutron-server
#      being away does not remove it. Missing in failureThreshold checks in a row: the kubelet restarts the agent. An
#      agent that has not written it yet since its start has START_ALLOWANCE for it: a busy node starts it slowly.
#      No verdict when Open vSwitch does not answer, or when the start script could not read the table's number.
#   2. every time: the thread of the agent's loop has moved since the last check. A hung loop waits without a limit, so its
#      thread never runs again, also when the flows are there. Everything a healthy loop waits for has a limit, an
#      unanswered RPC the longest (rpc_response_max_timeout, 10 minutes). Not moved for STILL_LIMIT, and the agent asks
#      Open vSwitch nothing either: the loop hangs. Silence alone is no proof: with neutron-server away and a new port on
#      the node, a healthy loop was silent for more than 10 minutes. No verdict before the thread is known.
#   3. every 10 minutes: upstream's check (RPC, br-int exists). Three failures in a row fail the probe, as before.
#      An agent that does not answer fails it after RPC_PROBE_TIMEOUT. It lasts longer only when RabbitMQ is away: no
#      verdict then. Before, the kubelet ended it after 580 s and counted that against the agent, and the other checks
#      would have to wait for it.
TABLE_FILE=/tmp/ovs-agent-marker.table
STARTED_FILE=/tmp/ovs-agent-started
SEEN_FILE=/tmp/ovs-agent-marker.seen
PID_FILE=/tmp/ovs-agent.pid
LOOP_THREAD=/tmp/ovs-agent-loop.thread
LOOP_MOVES=/tmp/ovs-agent-loop.moves
RPC_STATE=/tmp/ovs-agent-rpc.state
START_ALLOWANCE=600
STILL_LIMIT={{ add 120 (max 600 (int .Values.conf.neutron.DEFAULT.rpc_response_max_timeout) (int .Values.conf.neutron.DEFAULT.rpc_response_timeout)) }}

now=$(date +%s)
started=$(cat "${STARTED_FILE}" 2>/dev/null || echo 0)

# ovs-ofctl asks Open vSwitch directly, not through the agent
function marker_flows {
  set -o pipefail
  timeout 10 ovs-ofctl -O OpenFlow13 dump-flows br-int "table=$1" 2>/dev/null \
    | awk -v want="table=$1," 'index($0, want) { n++ } END { print n + 0 }'
}

# what the agent and Open vSwitch say to each other about br-int, for at most 5 s. heard: the agent asked or changed
# something (an ECHO does not count: another thread answers it). silent: it did not. unknown: we could not listen
function listen {
  local rc
  if timeout 5 ovs-ofctl -O OpenFlow13 snoop br-int 2>&1 \
      | grep -qE 'OFPST_[A-Z_]+ request|_MOD |BARRIER_REQUEST|BUNDLE_(CONTROL|ADD)'; then
    echo heard
  else
    rc=("${PIPESTATUS[@]}")
    [ "${rc[0]}" -eq 124 ] && echo silent || echo unknown
  fi
}

# the loop sleeps between two rounds (every 2 s). Other threads of the agent sleep too, but the loop's is the oldest of them:
# it starts them. Seen sleeping in 5 checks, it is known for the life of this process
function loop_hangs {
  local pid tid= seen=0 t moves last= since=0
  pid=$(cat "${PID_FILE}" 2>/dev/null) || return 1
  read -r tid seen 2>/dev/null < "${LOOP_THREAD}" || true
  if [ "${seen}" -lt 5 ]; then
    for t in $(ls "/proc/${pid}/task" 2>/dev/null | sort -n); do
      if [[ "$(cat "/proc/${pid}/task/${t}/wchan" 2>/dev/null)" == *nanosleep* ]]; then
        [ "${t}" = "${tid}" ] || seen=0
        echo "${t} $((seen + 1))" > "${LOOP_THREAD}"
        break
      fi
    done
    return 1
  fi
  moves=$(awk '/ctxt_switches/ { n += $2 } END { print n }' "/proc/${pid}/task/${tid}/status" 2>/dev/null) && [ -n "${moves}" ] || return 1
  read -r last since 2>/dev/null < "${LOOP_MOVES}" || true
  if [ "${moves}" != "${last}" ]; then
    echo "${moves} ${now}" > "${LOOP_MOVES}"
    return 1
  fi
  [ $((now - since)) -ge "${STILL_LIMIT}" ] && [ "$(listen)" = silent ]
}

table=$(cat "${TABLE_FILE}" 2>/dev/null || true)
if [[ "${table}" =~ ^[0-9]+$ ]] && flows=$(marker_flows "${table}"); then
  if [ "${flows}" -gt 0 ]; then
    touch "${SEEN_FILE}"
  elif [ -e "${SEEN_FILE}" ] || [ $((now - started)) -ge "${START_ALLOWANCE}" ]; then
    echo "neutron-openvswitch-agent's flows are not in br-int (table ${table} is empty): Open vSwitch has restarted and the agent's loop hangs, this node's machines have no network"
    exit 1
  fi
fi

if loop_hangs; then
  echo "the loop of neutron-openvswitch-agent has not moved for more than ${STILL_LIMIT} s: it hangs, and new machines on this node get no network"
  exit 1
fi

# upstream's initialDelaySeconds
[ $((now - started)) -ge 120 ] || exit 0

last=0
fails=0
if [ -s "${RPC_STATE}" ]; then
  read -r last fails < "${RPC_STATE}"
fi
if [ $((now - last)) -lt 570 ]; then
  [ "${fails}" -lt 3 ] || { echo "neutron-openvswitch-agent failed upstream's liveness check three times in a row"; exit 1; }
  exit 0
fi
# counted as failed until it has passed: the kubelet ends a check that takes longer than timeoutSeconds
echo "${now} $((fails + 1))" > "${RPC_STATE}"

function upstream_check {
/tmp/neutron-openvswitch-agent-readiness.sh || return 1

timeout "$((${RPC_PROBE_TIMEOUT:-60} + 60))" python \
    /tmp/health-probe.py \
    --config-file \
    /etc/neutron/neutron.conf \
{{- if include "helm-toolkit.utils.transport_dropin_active" (tuple . (include "neutron.transport_dropin_entries" . | fromJsonArray)) | fromJsonArray }}
    --config-dir \
    /etc/neutron/neutron.conf.d \
{{- end }}
    --config-file \
    /etc/neutron/plugins/ml2/openvswitch_agent.ini \
    --agent-queue-name \
    q-agent-notifier-tunnel-update \
{{- if and ( empty .Values.conf.neutron.DEFAULT.host ) ( .Values.pod.use_fqdn.neutron_agent ) }}
    --config-file \
    /tmp/pod-shared/neutron-agent.ini \
{{- end }}
{{- if .Values.pod.use_fqdn.neutron_agent }}
    --use-fqdn \
{{- end }}
    --liveness-probe
}

upstream_check && rc=0 || rc=$?
if [ "${rc}" -eq 0 ] || [ "${rc}" -eq 124 ]; then
  echo "${now} 0" > "${RPC_STATE}"
elif [ "${fails}" -ge 2 ]; then
  exit 1
fi
