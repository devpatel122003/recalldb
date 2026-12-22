# Harbor quotas (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Publish quotas
Each tenant may publish 2500 messages per second with a burst allowance of 5000. Bursts above the allowance receive E4290.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
