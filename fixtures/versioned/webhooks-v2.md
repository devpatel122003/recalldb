# Harbor webhooks (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Webhook signatures
Each webhook request carries an X-Harbor-Signature-256 header with an HMAC-SHA256 of the body. The SHA1 header is no longer sent.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
