# Harbor webhooks (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Webhook signatures
Each webhook request carries an X-Harbor-Signature header with an HMAC-SHA1 of the body.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
