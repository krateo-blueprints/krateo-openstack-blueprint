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

set -ex

{{- if .Values.pod.nofile.server }}
# RabbitMQ sizes its file-handle cache from the soft open-file limit it sees at
# boot, logging "Limiting to approx N file handles (M sockets)". That budget has
# to cover both client sockets and the segment/WAL files every quorum queue
# keeps open, and with quorum queues enabled a deployment reaches a few hundred
# of them easily -- neutron alone declares around 200.
#
# The container otherwise inherits the runtime's default soft limit, typically
# 1024, which leaves roughly 180 handles for sockets once the quorum queues have
# taken theirs. Past that the broker stops admitting connections and only lets a
# new one in as an old one closes: clients then sit unanswered until they give
# up, and the ones that suffer are whichever services open connections most
# often rather than whichever are at fault.
target={{ int .Values.pod.nofile.server }}
hard="$(ulimit -Hn)"
if [ "${hard}" != "unlimited" ] && [ "${target}" -gt "${hard}" ]; then
  # Cannot exceed the hard limit set by the container runtime; take what we can
  # and say so, rather than failing to start.
  echo "WARNING: requested nofile ${target} exceeds the hard limit ${hard}; using ${hard}"
  target="${hard}"
fi
ulimit -n "${target}" || echo "WARNING: could not raise the open-file limit to ${target}"
echo "open file limit: soft=$(ulimit -Sn) hard=$(ulimit -Hn)"
{{- end }}

function check_if_open () {
  HOST=$1
  PORT=$2
  timeout 10 bash -c "true &>/dev/null </dev/tcp/${HOST}/${PORT}"
}

function check_rabbit_node_health () {
  CLUSTER_SEED_NAME=$1
  # node_health_check, upstream's check, does nothing on RabbitMQ 4.x and always succeeds (measured on 4.3.9, #618).
  rabbitmq-diagnostics check_running -n "${CLUSTER_SEED_NAME}" -t 10 &>/dev/null
}

get_node_name () {
  TARGET_POD=$1
  POD_NAME_PREFIX="$(echo "${MY_POD_NAME}" | awk 'BEGIN{FS=OFS="-"}{NF--; print}')"
  echo "${RABBITMQ_NODENAME}" | awk -F "@${MY_POD_NAME}." "{ print \$1 \"@${POD_NAME_PREFIX}-${TARGET_POD}.\" \$2 }"
}

function check_rabbit_node_ready () {
  TARGET_POD=$1
  CLUSTER_SEED_NAME="$(get_node_name ${TARGET_POD})"
  CLUSTER_SEED_HOST="$(echo "${CLUSTER_SEED_NAME}" | awk -F '@' '{ print $NF }')"
  check_rabbit_node_health "${CLUSTER_SEED_NAME}" && \
  check_if_open "${CLUSTER_SEED_HOST}" "${PORT_HTTP}" && \
  check_if_open "${CLUSTER_SEED_HOST}" "${PORT_AMPQ}" && \
  check_if_open "${CLUSTER_SEED_HOST}" "${PORT_CLUSTERING}"
}

# forget_this_node <peer>: a node that comes back without its data is still listed as a member, of the cluster and of every
# queue. RabbitMQ would take it back under its old name, but nothing starts the member it had of the stream coordinator:
# measured on 4.3.9 (#618), the next broker lost that way took the coordinator's majority with it, and every stream, so
# every fanout, was down for good. So the cluster forgets this node before it joins as a new one.
function forget_this_node () {
  if rabbitmqctl -l --node "$1" -q cluster_status 2>/dev/null | grep -q "${RABBITMQ_NODENAME}"; then
    echo "$1 still lists this node, which has no data: forgetting it before it joins"
    END=$(($(date +%s) + 120))
    while ! rabbitmqctl -l --node "$1" forget_cluster_node "${RABBITMQ_NODENAME}"; do
      if [ "$(date +%s)" -gt "$END" ]; then
        echo "$1 did not forget this node in 120 s"
        exit 1
      fi
      sleep 5
    done
  fi
}

JOINED=false
# left by a container that stopped while it was joining, they would keep this one out of the Service for good
rm -f /tmp/rabbit-disable-readiness /tmp/rabbit-disable-liveness-probe
POD_INCREMENT=$(echo "${MY_POD_NAME}" | awk -F '-' '{print $NF}')
if ! [ "${POD_INCREMENT}" -eq "0" ] && ! [ -d "/var/lib/rabbitmq/mnesia" ] ; then
  echo 'This is not the 1st rabbit pod & has not been initialised'
  # disable liveness probe as it may take some time for the pod to come online.
  touch /tmp/rabbit-disable-liveness-probe
  POD_NAME_PREFIX="$(echo "${MY_POD_NAME}" | awk 'BEGIN{FS=OFS="-"}{NF--; print}')"
  for TARGET_POD in $(seq 0 +1 $((POD_INCREMENT - 1 ))); do
    END=$(($(date +%s) + 900))
    while ! check_rabbit_node_ready "${TARGET_POD}"; do
      sleep 5
      if [ "$(date +%s)" -gt "$END" ]; then
        echo "RabbitMQ pod ${TARGET_POD} not ready in time"
        exit 1
      fi
    done
  done

  function reset_rabbit () {
    rabbitmqctl shutdown || true
    find /var/lib/rabbitmq/* ! -name 'definitions.json' ! -name '.erlang.cookie' -exec rm -rf {} +
    exit 1
  }

  forget_this_node "$(get_node_name 0)"

  # Start RabbitMQ, but disable readiness from being reported so the pod is not
  # marked as up prematurely.
  touch /tmp/rabbit-disable-readiness
  rabbitmq-server &

  # Wait for server to start, and reset if it does not
  END=$(($(date +%s) + 180))
  while ! rabbitmqctl -q cluster_status; do
      sleep 5
      NOW=$(date +%s)
      [ $NOW -gt $END ] && reset_rabbit
  done

  # Wait for server to join cluster, reset if it does not
  POD_INCREMENT=$(echo "${MY_POD_NAME}" | awk -F '-' '{print $NF}')
  END=$(($(date +%s) + 180))
  while ! rabbitmqctl -l --node $(get_node_name 0) -q cluster_status | grep -q "$(get_node_name ${POD_INCREMENT})"; do
    sleep 5
    NOW=$(date +%s)
    [ $NOW -gt $END ] && reset_rabbit
  done

  # Shutdown the inital server
  rabbitmqctl shutdown

  rm -fv /tmp/rabbit-disable-readiness /tmp/rabbit-disable-liveness-probe
  JOINED=true
fi

# Pod 0 is the seed of the k8s peer discovery backend: a virgin seed node does
# not look for peers, it forms a cluster of its own. That is right on a fresh
# install, but when pod 0 alone comes back without data (its volume was lost or
# replaced and the node was removed with forget_cluster_node) the other members
# are still running, and a second one-node cluster appears under the same
# service. Join the running members instead. On a fresh install the other pods
# wait for pod 0 above, so none of them answers here and pod 0 forms the
# cluster as before.
if [ "${POD_INCREMENT}" -eq "0" ] && ! [ -d "/var/lib/rabbitmq/mnesia" ] ; then
  PEER_NODE=""
  for TARGET_POD in $(seq 1 +1 $(({{ int .Values.pod.replicas.server }} - 1))); do
    if check_rabbit_node_ready "${TARGET_POD}"; then
      PEER_NODE="$(get_node_name ${TARGET_POD})"
      break
    fi
  done
  if [ -n "${PEER_NODE}" ]; then
    echo "Pod 0 has no data but ${PEER_NODE} is running: joining that cluster"
    # Not ready, so the headless service does not publish this pod and no
    # client reaches the one-node cluster the first boot forms.
    touch /tmp/rabbit-disable-liveness-probe /tmp/rabbit-disable-readiness

    function abandon_join () {
      rabbitmqctl shutdown || true
      find /var/lib/rabbitmq/* ! -name 'definitions.json' ! -name '.erlang.cookie' -exec rm -rf {} +
      exit 1
    }

    forget_this_node "${PEER_NODE}"
    rabbitmq-server &
    END=$(($(date +%s) + 180))
    while ! rabbitmqctl -q cluster_status; do
      sleep 5
      [ "$(date +%s)" -gt "$END" ] && abandon_join
    done
    rabbitmqctl stop_app || abandon_join
    rabbitmqctl join_cluster "${PEER_NODE}" || abandon_join
    rabbitmqctl -l --node "${PEER_NODE}" -q cluster_status | grep -q "${RABBITMQ_NODENAME}" || abandon_join
    rabbitmqctl shutdown
    rm -fv /tmp/rabbit-disable-readiness /tmp/rabbit-disable-liveness-probe
    JOINED=true
  fi
fi

{{- if gt (int .Values.pod.replicas.server) 1 }}

# Krateo (#618): queues keep the members they were created with, so what was made while this node was away, or before it
# existed, has no copy here: with a first install at one replica, the loss of that one pod would still stop every queue of a
# cluster of three. Quorum queues grow by themselves (quorum_queue.continuous_membership_reconciliation in rabbitmq.conf).
# RabbitMQ has no such setting for streams, which carry every fanout, and it refuses a consumer on a node that has no copy
# of the stream (PRECONDITION_FAILED). So every node adds itself to the streams that lack it: every 5 s until two looks in a
# row find none, and then every 5 minutes. A node that has just joined is ready only after those two, or after 10 minutes.
# It reads the definitions, not list_queues: on a node that has just joined, that asks a stream coordinator which is not
# there yet, waits 60 s, prints an error and exits 0 (measured on 4.3.9). add_replica is what `rabbitmq-streams add_replica`
# calls.
if [ "${JOINED}" = "true" ]; then
  touch /tmp/rabbit-disable-readiness
fi
(
  set +ex
  BEGAN=$(date +%s)
  LOOKS=0
  while true; do
    ADDED="$(rabbitmqctl await_startup --timeout 60 >/dev/null 2>&1 && rabbitmqctl -s --timeout 300 eval '
      Missing = [amqqueue:get_name(Q) || Q <- rabbit_amqqueue:list(),
                 amqqueue:get_type(Q) =:= rabbit_stream_queue,
                 not lists:member(node(), maps:get(nodes, amqqueue:get_type_state(Q), []))],
      {length(Missing), [{element(2, N), element(4, N),
                          rabbit_stream_queue:add_replica(element(2, N), element(4, N), node())} || N <- Missing]}.' 2>&1)"
    if [ "${ADDED}" = '{0,[]}' ]; then
      LOOKS=$((LOOKS + 1))
    else
      LOOKS=0
      [ -z "${ADDED}" ] || echo "Streams this node had no copy of, and the result of adding it: ${ADDED}"
    fi
    if [ -f /tmp/rabbit-disable-readiness ]; then
      if [ "${LOOKS}" -ge 2 ] || [ $(($(date +%s) - BEGAN)) -gt 600 ]; then
        echo "This node has joined; looks in a row without a stream that lacks it: ${LOOKS}"
        rm -f /tmp/rabbit-disable-readiness
      fi
    fi
    if [ "${LOOKS}" -ge 2 ] || [ $(($(date +%s) - BEGAN)) -gt 600 ]; then sleep 300; else sleep 5; fi
  done
) &
{{- end }}
exec rabbitmq-server
