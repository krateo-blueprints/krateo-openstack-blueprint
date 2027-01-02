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

# krateo, for the liveness script (upstream divergence neutron-621-ovs-agent-hang). It counts failures of this process, not
# of the one before it (/tmp outlives the container), and takes the number of the marker flow's table from the neutron that
# runs here; without the number it does not judge the flows.
rm -f /tmp/ovs-agent-rpc.state /tmp/ovs-agent-loop.* /tmp/ovs-agent-marker.*
date +%s > /tmp/ovs-agent-started
# exec below keeps this number
echo $$ > /tmp/ovs-agent.pid
python -c 'from neutron_lib.plugins.ml2 import ovs_constants; print(int(ovs_constants.CANARY_TABLE))' \
  > /tmp/ovs-agent-marker.table || echo "no CANARY_TABLE in this neutron: the liveness check does not look at the flows"

exec neutron-openvswitch-agent \
  --config-file /etc/neutron/neutron.conf \
{{- if and ( empty .Values.conf.neutron.DEFAULT.host ) ( .Values.pod.use_fqdn.neutron_agent ) }}
  --config-file /tmp/pod-shared/neutron-agent.ini \
{{- end }}
{{- if .Values.conf.plugins.openvswitch_agent.agent.tunnel_types }}
  --config-file /tmp/pod-shared/ml2-local-ip.ini \
{{- end }}
{{- if .Values.conf.plugins.taas.taas.enabled }}
  --config-file /etc/neutron/plugins/ml2/taas.ini \
{{- end }}
  --config-file /etc/neutron/plugins/ml2/openvswitch_agent.ini \
  --config-file /etc/neutron/plugins/ml2/ml2_conf.ini \
  --config-dir /etc/neutron/neutron.conf.d
