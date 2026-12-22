# Harbor batch-publish (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Batching
Producers group msgs into batches of up to HARBOR_BATCH_BYTES, default 256 KB. A batch is sent after 5 ms even if it is not full.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
