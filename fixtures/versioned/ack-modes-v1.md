# Harbor ack-modes (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Acknowledgements
Consumers acknowledge each message individually. The --legacy-ack flag restores batch acknowledgement from release 0.9.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
