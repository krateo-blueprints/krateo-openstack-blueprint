---
type: Log
title: a link that opens the console in one project, also with single sign-on
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** `console.projectId` builds an address that opens Horizon in one project. With single sign-on a person without a
  Horizon session was stopped at Horizon's password form, and the project was lost.
- **Now:** docs/configuration.md names the four Horizon settings that make the link work, and what they change: Horizon's password
  form can no longer be reached. Measured with Keycloak and Chromium.
- **Upgrading:** nothing changes unless you set them.
