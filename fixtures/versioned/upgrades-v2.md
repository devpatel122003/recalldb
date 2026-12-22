# Harbor upgrades (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Rolling upgrade
Upgrade one broker at a time and wait until `harbor status` reports every partition in sync before moving to the next. Downgrades to v1 are not supported once v2 has written data.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
