# Harbor backup-restore (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Snapshots
Run `harbor snapshot create` to copy every partition to the snapshot directory. Pass --incremental to copy only segments written since the previous snapshot.

## Restore
Stop the node, then run `harbor snapshot restore <name>`. A restore replaces all local data.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
