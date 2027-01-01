{{- /* External networking (#307, P0). The inputs are `external.uplinks`, `external.mtu` and `external.networks`; this file
       turns them into (1) values for neutron (the uplink NIC of br-ex per node, the physnet MTU, the VLAN type driver),
       merged by templates/compositions.yaml, and (2) the plan templates/external-networks.yaml renders as neutron-kog
       CRs: one NeutronNetwork and one NeutronSubnet per `external.networks` entry.

       Everything here is a pure function of .Values and, for the subnets' network ids, of one named read of each
       NeutronNetwork CR. Off (no `external`), osh.external returns an empty plan and nothing is rendered or merged.

       The refusals fail the render, naming the field. Each has a case in hack/validate-external-network.py, and a mutant
       of it, which turns its condition off (the `refusal:<id>` markers below are what the mutants edit). */ -}}

{{- /* osh.ipInt: a dotted-quad IPv4 address as an integer, or "" when it is not one. Octets have no leading zero (a
       leading zero reads as octal in some parsers). */ -}}
{{- define "osh.ipInt" -}}
{{- $s := toString . -}}
{{- if regexMatch "^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}$" $s -}}
{{- $o := splitList "." $s -}}
{{- add (mul (int64 (index $o 0)) 16777216) (mul (int64 (index $o 1)) 65536) (mul (int64 (index $o 2)) 256) (int64 (index $o 3)) -}}
{{- end -}}
{{- end -}}

{{- /* osh.cidrRange: "<first>,<last>" (integers) of an IPv4 CIDR, or "" when it is not one. */ -}}
{{- define "osh.cidrRange" -}}
{{- $s := toString . -}}
{{- if regexMatch "^[0-9.]+/([0-9]|[12][0-9]|3[0-2])$" $s -}}
{{- $p := splitList "/" $s -}}
{{- $ip := include "osh.ipInt" (index $p 0) -}}
{{- if $ip -}}
{{- $size := int64 1 -}}
{{- range $i := until (int (sub 32 (int (index $p 1)))) -}}{{- $size = mul $size 2 -}}{{- end -}}
{{- $first := mul (div (int64 $ip) $size) $size -}}
{{- printf "%d,%d" $first (sub (add $first $size) 1) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* osh.externalPhysnets: the physical networks the umbrella can wire to br-ex, the bridge `external.uplinks` puts the
       uplink NIC on: those of neutron's OVS agent bridge_mappings (an explicit componentValues.neutron entry wins, else
       the chart's `external:br-ex`) whose bridge is br-ex. */ -}}
{{- define "osh.externalPhysnets" -}}
{{- $top := index . 0 -}}
{{- $n := (index ($top.Values.componentValues | default dict) "neutron") | default dict -}}
{{- $maps := dig "conf" "plugins" "openvswitch_agent" "ovs" "bridge_mappings" "external:br-ex" $n -}}
{{- $out := list -}}
{{- range $m := splitList "," (toString $maps) -}}
{{- $kv := splitList ":" (trim $m) -}}
{{- if and (eq (len $kv) 2) (eq (index $kv 1) "br-ex") -}}{{- $out = append $out (index $kv 0) -}}{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* osh.external (list $): the validated plan, as JSON; "{}" when nothing under `external` is set.
         networks   each entry with defaults filled in, its CR names, and its address ranges as integers
         uplinks    {default, byLabel, byHost} as given
         mtu        the physnet MTU, 0 when unset
         vlan       the physnets that carry a vlan network
       Refusals (the `refusal:<id>` markers are the mutants' handles):
         selection, credentials, no-uplink, duplicate, physnet, type-vlan, type-flat, cidr, gateway-cidr, pool-order,
         pool-cidr, pool-overlap, gateway-pool. */ -}}
{{- define "osh.external" -}}
{{- $top := index . 0 -}}
{{- $e := $top.Values.external | default dict -}}
{{- $up := $e.uplinks | default dict -}}
{{- $nets := $e.networks | default list -}}
{{- $mtu := int ($e.mtu | default 0) -}}
{{- $hasUplink := false -}}
{{- if or $up.default (gt (len ($up.byLabel | default list)) 0) (gt (len ($up.byHost | default dict)) 0) -}}{{- $hasUplink = true -}}{{- end -}}
{{- if or $hasUplink (gt (len $nets) 0) (gt $mtu 0) -}}
{{- $known := include "osh.externalPhysnets" (list $top) | fromJsonArray -}}
{{- $plan := dict "networks" (list) "uplinks" (dict "default" ($up.default | default "") "byLabel" ($up.byLabel | default list) "byHost" ($up.byHost | default dict)) "mtu" $mtu "vlan" (list) -}}
{{- if gt (len $nets) 0 -}}
{{- /* refusal:selection */ -}}
{{- if not (has "neutron" (splitList " " (include "osh.selected" (list $top)))) -}}
{{- fail (printf "\n\nexternal.networks declares %d network(s), but neutron is not selected, so nothing would create them.\n\nSelect neutron (profile: full, or enabled: [neutron]) or remove external.networks. README \"External networks\" (#307).\n" (len $nets)) -}}
{{- end -}}
{{- /* refusal:credentials */ -}}
{{- if not ($top.Values.kogCredentials | default dict).enabled -}}
{{- fail (printf "\n\nexternal.networks is set, but kogCredentials.enabled is not.\n\nThe networks are created by the neutron-kog operator, which needs admin credentials for provider networks: the clouds.yaml kogCredentials.enabled renders (Secret openstack-kog-clouds). Set kogCredentials.enabled: true and install neutron-kog with authBridge.cloudsSecret: openstack-kog-clouds. README \"External networks\" (#307).\n") -}}
{{- end -}}
{{- /* refusal:no-uplink */ -}}
{{- if not $hasUplink -}}
{{- fail (printf "\n\nexternal.networks declares %d network(s), but external.uplinks is empty: no node would have a NIC on br-ex, so floating IPs would reach nothing.\n\nSet external.uplinks.default, or byLabel or byHost, to the interface of each node that runs an L3 agent. README \"External networks\" (#307).\n" (len $nets)) -}}
{{- end -}}
{{- end -}}
{{- $seen := dict -}}
{{- $vlan := list -}}
{{- $out := list -}}
{{- range $i, $n := $nets -}}
{{- $at := printf "external.networks[%d]" $i -}}
{{- $name := toString $n.name -}}
{{- /* refusal:duplicate */ -}}
{{- if hasKey $seen $name -}}
{{- fail (printf "\n\n%s.name %q is also external.networks[%d].name. Network names must be unique.\n" $at $name (index $seen $name)) -}}
{{- end -}}
{{- $_ := set $seen $name $i -}}
{{- $physnet := $n.physnet | default "external" -}}
{{- /* refusal:physnet */ -}}
{{- if not (has $physnet $known) -}}
{{- fail (printf "\n\n%s.physnet %q is not a physical network wired to br-ex. Known: %s.\n\nThe uplinks go on br-ex, and the OVS agent maps a physnet to a bridge through bridge_mappings (default external:br-ex). README \"External networks\" (#307).\n" $at $physnet (join ", " $known)) -}}
{{- end -}}
{{- $type := $n.type | default "flat" -}}
{{- /* refusal:type-vlan */ -}}
{{- if and (eq $type "vlan") (not $n.segmentationId) -}}
{{- fail (printf "\n\n%s.type is vlan, so %s.segmentationId (the VLAN id, 1-4094) is required.\n" $at $at) -}}
{{- end -}}
{{- /* refusal:type-flat */ -}}
{{- if and (eq $type "flat") $n.segmentationId -}}
{{- fail (printf "\n\n%s.type is flat, so %s.segmentationId (%v) must not be set: a flat network has no segment.\n" $at $at $n.segmentationId) -}}
{{- end -}}
{{- if eq $type "vlan" -}}{{- $vlan = append $vlan $physnet | uniq -}}{{- end -}}
{{- $range := include "osh.cidrRange" $n.cidr -}}
{{- /* refusal:cidr */ -}}
{{- if not $range -}}
{{- fail (printf "\n\n%s.cidr %q is not an IPv4 CIDR (for example 203.0.113.0/24).\n" $at (toString $n.cidr)) -}}
{{- end -}}
{{- $r := splitList "," $range -}}
{{- $lo := int64 (index $r 0) -}}{{- $hi := int64 (index $r 1) -}}
{{- $gw := include "osh.ipInt" $n.gateway -}}
{{- /* refusal:gateway-cidr */ -}}
{{- if or (not $gw) (lt (int64 $gw) $lo) (gt (int64 $gw) $hi) -}}
{{- fail (printf "\n\n%s.gateway %q is not an IPv4 address inside %s.cidr %s.\n" $at (toString $n.gateway) $at $n.cidr) -}}
{{- end -}}
{{- $pools := list -}}
{{- range $j, $p := ($n.allocationPools | default list) -}}
{{- $pat := printf "%s.allocationPools[%d]" $at $j -}}
{{- $s := include "osh.ipInt" $p.start -}}{{- $f := include "osh.ipInt" $p.end -}}
{{- /* refusal:pool-order */ -}}
{{- if or (not $s) (not $f) (gt (int64 $s) (int64 $f)) -}}
{{- fail (printf "\n\n%s start %q and end %q must be IPv4 addresses with start <= end.\n" $pat (toString $p.start) (toString $p.end)) -}}
{{- end -}}
{{- /* refusal:pool-cidr */ -}}
{{- if or (lt (int64 $s) $lo) (gt (int64 $f) $hi) -}}
{{- fail (printf "\n\n%s (%s-%s) is outside %s.cidr %s.\n" $pat $p.start $p.end $at $n.cidr) -}}
{{- end -}}
{{- /* refusal:gateway-pool */ -}}
{{- if and (ge (int64 $gw) (int64 $s)) (le (int64 $gw) (int64 $f)) -}}
{{- fail (printf "\n\n%s.gateway %s is inside %s (%s-%s). The gateway is the physical router's own address; neutron would hand it out as a floating IP.\n" $at $n.gateway $pat $p.start $p.end) -}}
{{- end -}}
{{- range $k, $q := $pools -}}
{{- /* refusal:pool-overlap */ -}}
{{- if and (le (int64 $s) (int64 $q.last)) (le (int64 $q.first) (int64 $f)) -}}
{{- fail (printf "\n\n%s (%s-%s) overlaps %s.allocationPools[%d] (%s-%s).\n" $pat $p.start $p.end $at $k $q.startText $q.endText) -}}
{{- end -}}
{{- end -}}
{{- $pools = append $pools (dict "first" (int64 $s) "last" (int64 $f) "startText" (toString $p.start) "endText" (toString $p.end)) -}}
{{- end -}}
{{- $item := dict "name" $name "physnet" $physnet "type" $type "cidr" (toString $n.cidr) "gateway" (toString $n.gateway) "crName" (printf "external-%s" $name) -}}
{{- if $n.segmentationId -}}{{- $_ := set $item "segmentationId" (int $n.segmentationId) -}}{{- end -}}
{{- $_ := set $item "pools" (list) -}}
{{- range $q := $pools -}}{{- $_ := set $item "pools" (append (index $item "pools") (dict "start" $q.startText "end" $q.endText)) -}}{{- end -}}
{{- $out = append $out $item -}}
{{- end -}}
{{- $_ := set $plan "networks" $out -}}
{{- $_ := set $plan "vlan" $vlan -}}
{{- toJson $plan -}}
{{- else -}}
{{- "{}" -}}
{{- end -}}
{{- end -}}

{{- /* osh.externalNeutronValues (list $): what the plan passes neutron, as YAML, merged UNDER componentValues by
       compositions.yaml. Nothing when `external` is off.
         uplinks.default            conf.auto_bridge_add.br-ex: <nic>, for every node the OVS agent runs on; with only
                                    byLabel or byHost, br-ex: "null" (a bridge with no uplink) for the other nodes
         uplinks.byLabel / byHost   one helm-toolkit DaemonSet override each (conf.overrides.neutron_ovs-agent), whose conf
                                    sets conf.auto_bridge_add.br-ex for the nodes it selects; each gets its own
                                    neutron-etc Secret and DaemonSet
         mtu                        conf.plugins.ml2_conf.ml2.physical_network_mtus: external:<mtu>
         a vlan network             `vlan` among the ML2 type drivers, and its physnet in ml2_type_vlan.network_vlan_ranges
                                    (a physnet with no range: provider VLANs only, no tenant allocation) */ -}}
{{- define "osh.externalNeutronValues" -}}
{{- $plan := include "osh.external" . | fromJson -}}
{{- if $plan.uplinks -}}
{{- $out := dict -}}
{{- $conf := dict -}}
{{- if $plan.uplinks.default -}}{{- $_ := set $conf "auto_bridge_add" (dict "br-ex" $plan.uplinks.default) -}}{{- end -}}
{{- $labels := list -}}
{{- range $l := $plan.uplinks.byLabel -}}
{{- $labels = append $labels (dict "label" (dict "key" $l.key "values" (list (toString $l.value))) "conf" (dict "auto_bridge_add" (dict "br-ex" $l.interface))) -}}
{{- end -}}
{{- $hosts := list -}}
{{- range $h, $nic := $plan.uplinks.byHost -}}
{{- $hosts = append $hosts (dict "name" $h "conf" (dict "auto_bridge_add" (dict "br-ex" $nic))) -}}
{{- end -}}
{{- /* With no default the nodes no entry selects still need br-ex (bridge_mappings names it, and the OVS agent stops when a mapped bridge is missing): the string "null" is the init's own "no uplink" (a null here is dropped by some helm versions, and then no bridge is created). */ -}}
{{- if and (not $plan.uplinks.default) (or $labels $hosts) -}}{{- $_ := set $conf "auto_bridge_add" (dict "br-ex" "null") -}}{{- end -}}
{{- $ov := dict -}}
{{- if $labels -}}{{- $_ := set $ov "labels" $labels -}}{{- end -}}
{{- if $hosts -}}{{- $_ := set $ov "hosts" $hosts -}}{{- end -}}
{{- if $ov -}}{{- $_ := set $conf "overrides" (dict "neutron_ovs-agent" $ov) -}}{{- end -}}
{{- $ml2 := dict -}}
{{- if gt (int $plan.mtu) 0 -}}{{- $_ := set $ml2 "physical_network_mtus" (printf "external:%d" (int $plan.mtu)) -}}{{- end -}}
{{- $mlc := dict -}}
{{- if $plan.vlan -}}
{{- $_ := set $ml2 "type_drivers" "flat,vxlan,vlan" -}}
{{- $_ := set $mlc "ml2_type_vlan" (dict "network_vlan_ranges" (join "," $plan.vlan)) -}}
{{- end -}}
{{- if $ml2 -}}{{- $_ := set $mlc "ml2" $ml2 -}}{{- end -}}
{{- if $mlc -}}{{- $_ := set $conf "plugins" (dict "ml2_conf" $mlc) -}}{{- end -}}
{{- if $conf -}}{{- toYaml (dict "conf" $conf) -}}{{- end -}}
{{- end -}}
{{- end -}}

{{- /* osh.externalSubnets (list $): the subnets this render may emit, as JSON {emit: [{...network, networkId}], pending:
       [names]}. A subnet needs its network's neutron id, which only exists once neutron-kog created the NeutronNetwork
       and reported status.network.id, so it is emitted from the first render that finds that id. Once the subnet CR
       exists it keeps the network id it was created with, so a render that cannot read the network (a blip) never drops
       a live subnet: a release that stops rendering an object deletes it (#68). Offline (no cluster) every subnet is
       emitted with a placeholder id so the gates see its shape. `replace` lists the pending subnets whose live CR names
       another network than the one there now: templates/external-networks.yaml lets those CRs go. */ -}}
{{- define "osh.externalSubnets" -}}
{{- $top := index . 0 -}}
{{- $plan := include "osh.external" (list $top) | fromJson -}}
{{- $live := lookup "apiextensions.k8s.io/v1" "CustomResourceDefinition" "" "compositiondefinitions.core.krateo.io" -}}
{{- $ns := $top.Release.Namespace -}}
{{- $emit := list -}}
{{- $pending := list -}}
{{- $replace := list -}}
{{- range $n := ($plan.networks | default list) -}}
{{- $net := lookup "network.openstack.krateo.io/v2-0" "NeutronNetwork" $ns $n.crName | default dict -}}
{{- $sub := lookup "network.openstack.krateo.io/v2-0" "NeutronSubnet" $ns $n.crName | default dict -}}
{{- $id := dig "status" "network" "id" "" $net -}}
{{- $was := dig "spec" "subnet" "network_id" "" $sub -}}
{{- if not $id -}}{{- $id = $was -}}{{- end -}}
{{- if and (not $id) (not $live) -}}{{- $id = printf "<id of NeutronNetwork %s>" $n.crName -}}{{- end -}}
{{- if and $was (ne $was $id) -}}
{{- $pending = append $pending $n.crName -}}
{{- $replace = append $replace $n.crName -}}
{{- else if $id -}}
{{- $emit = append $emit (merge (dict "networkId" $id) $n) -}}
{{- else -}}
{{- $pending = append $pending $n.crName -}}
{{- end -}}
{{- end -}}
{{- toJson (dict "emit" $emit "pending" $pending "replace" $replace) -}}
{{- end -}}
