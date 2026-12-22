# Harbor encryption-at-rest (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Disk encryption
Set HARBOR_DISK_KEY_FILE to a 32-byte key file to encrypt segment files with AES-256-GCM. Send SIGHUP to reload the key without a restart.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
