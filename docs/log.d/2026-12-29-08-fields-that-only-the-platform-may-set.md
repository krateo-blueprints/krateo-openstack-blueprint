---
type: Log
title: Fields that only the platform may set
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **Now:** some fields of an order belong to the platform, for example images and the chart repository. Only the
  umbrella's own controller and holders of the new ClusterRole `openstack-privileged-fields` can set or change them.
  Roles that allow every action on every resource, such as `cluster-admin`, hold the right as well. This is on by
  default in `openstack-capabilities` and applies only where `openstack-capabilities` is installed. README, "Fields that only the platform may set", lists the fields
  and who may set each.
- **Also:** text fields are checked and quoted. A one-line value with a line break is refused.
- Horizon's `True`/`False` settings take `true`/`false` or `"True"`/`"False"`, in any case, or a number, and are
  written as `True` or `False`; a key of `conf.horizon.local_settings.config.raw` is a Python name, alone or with
  an index such as `["key"]`, and its value may span lines. libvirt's
  `conf.dynamic_options.libvirt.listen_address` takes an address or a host name and `listen_interface` an interface
  name; either may be empty. neutron's `network.interface.tunnel` takes an interface name (letters, digits, `_ . : -`,
  at most 15) and `storage.ceph.sourceNamespace` a namespace name; both may stay empty. A longer value, a space or,
  for the namespace, a capital never named an interface or a namespace, and is refused.
- Horizon's `conf.horizon.local_settings.config.pwd_validator_regex` was written inside a Python `'...'` text, where a
  doubled backslash was read as one; it is now taken as written, and the default, with single backslashes, is unchanged.
- An order that is accepted today can be refused after the update if it sets or changes one of these fields without
  the right.
- **Before updating:** install `openstack-capabilities` first. If a chart or a person sets one of the listed fields
  today, bind `openstack-privileged-fields` for them. Images from other registries need the setting
  `krateo-system/openstack-platform-limits`. During a version change, list the running version under
  `privilegedFields.controller.versions`, so both versions' controllers are bound. An existing order that holds null,
  an empty text or an empty list at one of these fields is refused when it is rendered; remove the key. Horizon's
  `True`/`False` settings take `true`/`false` or `"True"`/`"False"`; any other value is refused. An interface name
  or a namespace name that no interface or namespace could have is refused. `conf.libvirt` is one of these
  fields.
  After installing or updating `openstack-capabilities`, wait until one order that sets a listed field is refused
  before any order is created. In our test on kind the policy refused 2 seconds after the first install and at once
  after an update or going back; wait for the refusal rather than a number of seconds.
- **Tested with:** kind (Kubernetes 1.36, one node), where core-provider does not serve the umbrella: the admission
  check, accepted by the API server with no type-check warnings, about 60–70 ms for admission plus a server dry run of
  a whole order; two updates of the policy, during which a refusal asked throughout never passed; the render-time check
  and its ConfigMap in the component charts, and the umbrella's refusal; the orders of earlier versions. A `null` in
  `componentValues` is kept by the API server as sent. Not measured: the refusal through core-provider's own render;
  inside a customer's own platform (a virtual cluster per customer).
