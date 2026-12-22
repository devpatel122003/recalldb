# Harbor error-codes (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Lease errors
E4012 means the consumer lease expired before the message was acknowledged. The broker redelivers the message to another consumer.

## Quota errors
E4290 means the tenant exceeded its publish quota for the current second.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
