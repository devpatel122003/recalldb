# Harbor tls (v1)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Transport security
Enable TLS with tls_enabled = true and point tls_cert_file at a PEM bundle. Clients verify the server certificate only.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
