---
type: Log
title: blueprint contract v2, and one source for the capability set
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **The descriptor is blueprint contract v2 (#511).** The values key is `blueprintContract` (`blueprint` for `service`,
  `version: v2`), the descriptor ConfigMap is `<name>-blueprint-descriptor` with label `krateo.io/blueprint-descriptor` and data key
  `blueprintContract.yaml`. The per-cluster chart `openstack-capabilities` and its generator take the same key.
  - **A Composition created by 0.3.74 or 0.3.75 needs no manual step.** It stores the retired `serviceContract` block; the render
    ignores it (it is not refused), and `hack/validate-capability-roles.py` renders the 0.3.75 block
    (`hack/fixtures/openstack-0.3.75-serviceContract.values.yaml`) against this chart to prove the output does not move.
  - **A deployer's own `serviceContract` override is dropped, and recorded.** Read from core-provider's source (2.13.171; the
    mechanism predates 2.13.160), not measured here: the served 0.3.76 CRD version is structural, so `spec.serviceContract` is pruned
    on read and never reaches the render (`internal/tools/crd/fieldloss/fieldloss.go`). Migration relabels each instance by writing it
    through the new version; that drops the field from storage and records it: a Warning Event `CompositionFieldsPruned` (reason
    `VersionMigration`) names `spec.serviceContract`, and the dropped value is kept in the annotation `krateo.io/pruned-fields` (or
    `krateo.io/pruned-fields-truncated`). To find an old override, read that event or annotation and move the value to
    `blueprintContract`. No core-provider write path refuses the object. The live 0.3.74 to 0.3.76 run will measure this.
  - **The CompositionDefinition label is not added here.** This repo's `compositiondefinition.yaml` never carried the v1 label
    `krateo.io/cmp-service`, so there is nothing to rename; the v2 label `krateo.io/blueprint-contract` opts a CompositionDefinition in
    to the registration policy, which wants a blueprint record, and that is a rollout decision.
  - **`contract-emitter.yaml` is not part of this change:** the emitter was removed in 0.3.68.
- **One source for the capability set (#232).** The set lives in `blueprints/openstack/capabilities/values.yaml` and nowhere else.
  The umbrella's descriptor publishes a generated copy (`blueprints/openstack/chart/files/capabilities.yaml`), so it advertises
  exactly what the cluster enforces. A Composition that sets `blueprintContract.capabilities` is refused at render time, with a message
  pointing at the per-cluster chart; the per-cluster chart's schema pins the set as a `const`, so a `-f` override is refused too.
  `hack/gen-capabilities-chart.py` now generates the copy, the schema and the shared template from that source, and its `--check` fails on
  a hand edit of any of them. The README no longer says to pass the Composition's values to the chart.
- **A gate for leftover v1 names.** `hack/validate-no-v1-contract.py` fails on `serviceContract`, `service-descriptor` or `cmp-service` in
  any chart's templates, values or schema, and fails when it scans nothing.
