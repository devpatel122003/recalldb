# Harbor consumer-groups (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Group membership
HARBOR_GROUP_SESSION_TIMEOUT sets how long the broker waits for a heartbeat before removing a consumer from its group. The default is 45 s.

## Rebalancing
Rebalancing is incremental: only the partitions that move to another consumer are paused.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
