# Harbor log-shipping (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Broker logs
Set HARBOR_LOG_FORMAT=json to write one JSON object per line. Logs rotate at 100 MB and 10 files are kept.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
