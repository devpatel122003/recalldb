# Harbor connection-pool (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Pool size
Each broker keeps at most HARBOR_POOL_MAX client connections, default 500. Connections idle for 10 minutes are closed.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
