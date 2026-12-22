# Harbor retention (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Message retention
Acknowledged messages are deleted after retention_hours = 72. Unacknowledged messages are kept until their lease policy gives up.

## Tiered storage
With tiered_storage = true, segments older than 6 hours move to object storage.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
