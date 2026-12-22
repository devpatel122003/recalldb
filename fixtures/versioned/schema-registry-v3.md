# Harbor schema-registry (v3)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Compatibility
Producers attach a schema id to each message. The registry checks backward and forward compatibility. Set HARBOR_SCHEMA_MODE=full to require both.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
