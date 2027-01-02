---
type: Log
title: An agent that hangs after a restart of Open vSwitch is restarted by itself
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Before:** when Open vSwitch restarted on a node, the node's `neutron-ovs-agent` hung for good (OpenStack 2026.1:
  neutron waits without a limit for an answer that os-ken 4.1.2 loses). Open vSwitch ran without flows, so the node's
  running machines had no network and new ones ended in `ERROR`, while the pod stayed Ready and the agent "alive".
  Measured on 0.3.89: 30 of 30 agents in 6 restarts.
- **Now:** every 30 s the agent's liveness script asks Open vSwitch for the agent's own marker flow (table 23 of `br-int`;
  the number comes from the neutron in the image). Missing 4 times in a row, the agent is restarted.
- **Also:** an agent that stood still itself (45 s in our test) hangs while its flows stay. The script looks whether the
  thread of the agent's loop moves. Still for 12 minutes, and asking Open vSwitch nothing, the agent is restarted.
  12 minutes, because one unanswered RPC can hold a healthy loop for 10 (`rpc_response_max_timeout`).
- **No verdict** while Open vSwitch does not answer, and in the first 10 minutes of an agent that has not written its flow
  yet. Upstream's RPC check keeps its 10 minutes and its first 120 s, and is given up without a verdict when RabbitMQ is
  away.
- **Updating:** all Neutron pods are replaced once, the agents one node at a time; no ping lost in our test.
- **Tested with:** kind, 5 nodes, 0.3.89 with this chart. After 3 restarts of all `openvswitch`
  pods, 15 of 15 agents came back by themselves and the machines answered again after 143 to 161 s. An agent that had
  stood still was restarted after 20 minutes. RabbitMQ or neutron-server away for 40 minutes, full CPU load and 240 more
  ports restarted no running agent. README, "When Open vSwitch restarts", has the figures and the limits.
- OpenStack 2026.2 has both upstream fixes (neutron ad15787, os-ken d5f3514).
