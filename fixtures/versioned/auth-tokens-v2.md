# Harbor auth-tokens (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Access tokens
Tokens issued by harbor auth issue are valid for 1 hour. Refresh before expiry with harbor auth refresh. Service accounts may request up to 24 hours with --ttl.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
