---
type: Log
title: barbican stores secrets again, with a key-encryption key generated per install
description: Log entry, rendered into docs/log.md by hack/render-log.py.
---
- **What happened:** on OpenStack 2026.1 every `POST /v1/secrets` answered HTTP 500. barbican-api logged "SimpleCrypto KEK is undefined", then `CryptoPluginNotFound`.
- **Why:** in 2026.1 `[simple_crypto_plugin] kek` has no default, so the well-known default the chart's comment described no longer exists. With no kek the plugin cannot start and nothing can be stored.
- **Now:** the umbrella generates the kek once per install (`openstack-credential-barbican-simple-crypto-kek`, selected with barbican). barbican-api and the db-sync Job read it from the drop-in `83-simple-crypto-kek.conf`, never from a ConfigMap or values. It is never rotated or regenerated: every stored secret depends on it. A kek set in values is kept and no second one is delivered; another secret store plugin gets none. `hack/validate-barbican-kek.py` fails when barbican renders without a kek source for the default plugin.
- **Upgrading:** nothing to set. An install that could not store secrets holds nothing encrypted. barbican-api rolls once.
