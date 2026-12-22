# Harbor rebalancing (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Partition moves
After adding a broker, run `harbor rebalance start`. Moves are throttled to HARBOR_REBALANCE_MBPS, default 50 megabytes per second.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
