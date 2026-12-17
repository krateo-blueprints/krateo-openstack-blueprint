---
type: Log
title: the instance publishes its console's address
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **`status.url` and `status.urlLabel` on the Openstack resource.** New values `console.url` (empty, or a full `https` URL without spaces,
  braces or `user:password@`) and `console.label` (default `Open the console`). Two `statusDataTemplate` entries in the
  CompositionDefinition publish them.
  - **Where the address comes from.** `console.url` when set; otherwise `https://horizon.<baseDomain>` with `publicEndpoints` enabled and
    Horizon managed; otherwise none. An explicit url wins.
  - **A project deep link.** `console.projectId` (empty, or `^[A-Za-z0-9_-]{1,64}$`) turns the derived address into Horizon's project switch,
    `https://horizon.<baseDomain>/auth/switch/<projectId>/`. It does not affect an explicit `console.url`, and a malformed id is refused by the schema.
  - **Nothing stale.** With no address both expressions return `null`, never `empty`: null clears the field, `empty` leaves the old value.
    `urlLabel` is null exactly when `url` is. A spec from before this value existed gives no address.
  - **No component changes.** Only the status projection reads the values; every spec and the umbrella render are byte-identical.
  - **A gate.** `hack/validate-console-link.py` executes the expressions over each case and fails on `empty`, on an example address
    reaching the status, and on seven injected defects.
