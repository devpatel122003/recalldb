# Harbor replication (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Replicas
Each partition is copied to HARBOR_REPLICAS brokers (default 3). A write is acknowledged when a majority of replicas have stored it.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
