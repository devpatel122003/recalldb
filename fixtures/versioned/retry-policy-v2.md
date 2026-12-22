# Harbor retry-policy (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Client retries
HARBOR_RETRY_MAX sets how many times a producer resends a publish that failed with a transient error. The default is 6. Backoff is exponential, starting at 100 ms and doubling up to 3.2 s.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
