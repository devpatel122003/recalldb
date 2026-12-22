# Harbor storage-tiering (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Tiered storage
Segments older than HARBOR_TIER_AFTER (default 7 days) are copied to object storage. The local copy is deleted after the upload is verified.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
