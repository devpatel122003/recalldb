# Harbor metrics-faq (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Metrics endpoint
Prometheus metrics are served on port 9100 at /metrics. This FAQ copy is kept for operators upgrading from release 0.9.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
