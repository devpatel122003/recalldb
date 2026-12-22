# Harbor error-codes (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Lease errors
E4012 means the consumer lease expired before the message was acknowledged. Since v2 the broker also emits E4013 when a lease is revoked by an operator.

## Quota errors
E4290 means the tenant exceeded its publish quota for the current second.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
