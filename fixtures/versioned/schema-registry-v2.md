# Harbor schema-registry (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Compatibility
Producers attach a schema id to each message. The registry checks backward compatibility only: a new schema must still be readable by consumers built for the previous one.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
