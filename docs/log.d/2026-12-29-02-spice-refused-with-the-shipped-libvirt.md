---
type: Log
title: SPICE consoles are refused with the libvirt image this blueprint ships
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
The consoles run on 0.3.86-dev.g765dca6 measured noVNC and serial end to end (route, session, bad token, bad
origin, browser, idle cut). SPICE did not start: the libvirt image's QEMU has no SPICE or QXL module, so nova-compute
failed the server with "spice graphics are not supported with this QEMU". A server built under noVNC went to ERROR on
a hard reboot after the switch, because nova writes the domain again with SPICE graphics.

So `componentValues.nova.console.console_kind: spice` is now refused by templates/console-kind.yaml unless
`componentValues.libvirt.images.tags.libvirt` names an image of one's own. The refusal is a template, so it holds
without the schema and without publicEndpoints. hack/validate-console-kind.sh renders the cases;
hack/validate-public-endpoints.py checks the SPICE route with an image of one's own.
