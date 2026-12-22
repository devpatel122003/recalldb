# Harbor audit-log (v2)

## Overview
This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml or from environment variables with the HARBOR_ prefix. Restart every node after changing them.

## Audit records
Every admin API call is written to the audit log with the caller, the action and the result. Audit records are kept for 400 days.

## Integrity
Each record is signed with an Ed25519 key so that tampering can be detected.

## Troubleshooting
If a node logs a configuration warning, compare its effective settings with `harbor config dump` and check that every node in the cluster runs the same release.
