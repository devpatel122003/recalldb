# Harbor dead-letter (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Dead-letter queue
After dlq_max_deliveries = 10 failed deliveries a message moves to the dead-letter queue named <queue>.dlq. Replay it with harbor dlq replay.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
