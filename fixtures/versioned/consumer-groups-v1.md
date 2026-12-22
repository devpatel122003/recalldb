# Harbor consumer-groups (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Group membership
HARBOR_GROUP_SESSION_TIMEOUT sets how long the broker waits for a heartbeat before removing a consumer from its group. The default is 10 s.

## Rebalancing
Rebalancing stops every consumer in the group until all partitions are reassigned.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
