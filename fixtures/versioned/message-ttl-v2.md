# Harbor message-ttl (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Expiry
A message with the time-to-live header set is dropped once it is older than that many seconds. Expired messages are counted in harbor_expired_total.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
