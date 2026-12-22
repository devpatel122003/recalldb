"""Generate the version-aware test set: fixtures/versioned/*.md and evaluation/versioned_queries.json.

The documents describe a fictional message broker ("Harbor"). They were written
for this repository; no real product documentation is copied. Each family is one
document that exists in two or three releases with mostly identical text, so the
set stresses near-duplicates and version filters rather than topic matching.

Query kinds
  identifier   exact config keys, flags, error codes
  paraphrase   the same fact asked without the key words
  version      a fact that differs by release, asked for one release
  compare      what changed between two releases (needs both)
  wrong        asks for a release where the fact does not exist -> must abstain
  none         nothing in the corpus answers it -> must abstain

A third split, "fresh", holds families written after the held-out results were
known and committed before the grounded-evidence rule was written; see BENCHMARKS.md.
A fourth split, "probe", was committed before any rule for questions about things
the corpus never mentions, and is meant to be measured once after that rule.
A fifth split, "probe2", was committed before the wording-variant fix to the
release-gap rule and before any answerability model was tried.

Families are split into tuning and held-out by family, never by query, so near
duplicate wording cannot leak from tuning into evaluation. Run from the repo root:
    python -m evaluation.make_versioned
"""

from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "fixtures" / "versioned"
QUERIES = ROOT / "evaluation" / "versioned_queries.json"
SEED = 20261222

BOILER = {
    "Overview": "This page belongs to the Harbor broker operations guide. Settings are read at startup from harbor.toml "
    "or from environment variables with the HARBOR_ prefix. Restart every node after changing them.",
    "Troubleshooting": "If a node logs a configuration warning, compare its effective settings with `harbor config dump` "
    "and check that every node in the cluster runs the same release.",
}

# family: {version: {section: text}}, queries: list of (kind, query, version filter, [(version, quote)], versions pair)
FAMILIES: list[dict] = [
    {
        "doc": "retry-policy",
        "sections": {
            "v1": {
                "Client retries": "HARBOR_RETRY_MAX sets how many times a producer resends a publish that failed "
                "with a transient error. The default is 3. Each attempt waits a fixed 200 ms backoff."
            },
            "v2": {
                "Client retries": "HARBOR_RETRY_MAX sets how many times a producer resends a publish that failed "
                "with a transient error. The default is 6. Backoff is exponential, starting at 100 ms and doubling "
                "up to 3.2 s."
            },
        },
        "queries": [
            ("identifier", "HARBOR_RETRY_MAX default", "v2", [("v2", "The default is 6.")], None),
            (
                "paraphrase",
                "how many times does a producer try again after a temporary publish failure",
                "v1",
                [("v1", "The default is 3.")],
                None,
            ),
            (
                "compare",
                "what changed in retry backoff between v1 and v2",
                None,
                [("v1", "fixed 200 ms backoff"), ("v2", "Backoff is exponential")],
                ["v1", "v2"],
            ),
        ],
    },
    {
        "doc": "error-codes",
        "sections": {
            "v1": {
                "Lease errors": "E4012 means the consumer lease expired before the message was acknowledged. "
                "The broker redelivers the message to another consumer.",
                "Quota errors": "E4290 means the tenant exceeded its publish quota for the current second.",
            },
            "v2": {
                "Lease errors": "E4012 means the consumer lease expired before the message was acknowledged. "
                "Since v2 the broker also emits E4013 when a lease is revoked by an operator.",
                "Quota errors": "E4290 means the tenant exceeded its publish quota for the current second.",
            },
        },
        "queries": [
            ("identifier", "E4013", "v2", [("v2", "E4013 when a lease is revoked by an operator")], None),
            ("wrong", "what does E4013 mean", "v1", [], None),
            ("identifier", "E4290 quota", "v1", [("v1", "E4290 means the tenant exceeded its publish quota")], None),
        ],
    },
    {
        "doc": "tls",
        "sections": {
            "v1": {
                "Transport security": "Enable TLS with tls_enabled = true and point tls_cert_file at a PEM bundle. "
                "Clients verify the server certificate only."
            },
            "v2": {
                "Transport security": "Enable TLS with tls_enabled = true and point tls_cert_file at a PEM bundle. "
                "Clients verify the server certificate only.",
                "Mutual TLS": 'Set tls_client_auth = "require" to make every client present a certificate signed '
                "by tls_client_ca_file.",
            },
        },
        "queries": [
            (
                "paraphrase",
                "how do I force clients to present their own certificates",
                "v2",
                [("v2", 'tls_client_auth = "require"')],
                None,
            ),
            ("wrong", "configure mutual TLS client certificates", "v1", [], None),
            ("none", "how do I rotate the TLS certificate without a restart", None, [], None),
        ],
    },
    {
        "doc": "ack-modes",
        "sections": {
            "v1": {
                "Acknowledgements": "Consumers acknowledge each message individually. The --legacy-ack flag "
                "restores batch acknowledgement from release 0.9."
            },
            "v2": {
                "Acknowledgements": "Consumers acknowledge each message individually or with ack_batch_size up "
                "to 256 messages. The --legacy-ack flag was removed."
            },
        },
        "queries": [
            (
                "identifier",
                "--legacy-ack",
                "v1",
                [("v1", "The --legacy-ack flag restores batch acknowledgement")],
                None,
            ),
            (
                "version",
                "maximum number of messages in one acknowledgement batch",
                "v2",
                [("v2", "ack_batch_size up to 256 messages")],
                None,
            ),
            (
                "compare",
                "compare --legacy-ack between v1 and v2",
                None,
                [("v1", "The --legacy-ack flag restores"), ("v2", "The --legacy-ack flag was removed.")],
                ["v1", "v2"],
            ),
        ],
    },
    {
        "doc": "metrics",
        "sections": {
            "v1": {
                "Metrics endpoint": "Prometheus metrics are served on port 9100 at /metrics. Scrape every 15 seconds."
            },
            "v2": {
                "Metrics endpoint": "Prometheus metrics are served on port 9464 at /metrics. Scrape every 15 seconds."
            },
        },
        "queries": [
            ("version", "which port serves metrics", "v2", [("v2", "port 9464")], None),
            # The FAQ copy states the same v1 fact, so it is also a correct citation.
            (
                "version",
                "which port serves metrics",
                "v1",
                [("v1", "port 9100"), ("v1@metrics-faq", "port 9100")],
                None,
            ),
            (
                "compare",
                "metrics port changed between releases",
                None,
                [("v1", "port 9100"), ("v2", "port 9464")],
                ["v1", "v2"],
            ),
        ],
    },
    {
        "doc": "metrics-faq",
        "sections": {
            "v1": {
                "Metrics endpoint": "Prometheus metrics are served on port 9100 at /metrics. This FAQ copy is kept "
                "for operators upgrading from release 0.9."
            },
        },
        "queries": [
            (
                "paraphrase",
                "where do operators upgrading from 0.9 find the metrics copy",
                "v1",
                [("v1", "This FAQ copy is kept")],
                None,
            ),
        ],
    },
    {
        "doc": "retention",
        "sections": {
            "v1": {
                "Message retention": "Acknowledged messages are deleted after retention_hours = 24. Unacknowledged "
                "messages are kept until their lease policy gives up."
            },
            "v2": {
                "Message retention": "Acknowledged messages are deleted after retention_hours = 72. Unacknowledged "
                "messages are kept until their lease policy gives up.",
                "Tiered storage": "With tiered_storage = true, segments older than 6 hours move to object storage.",
            },
            "v3": {
                "Message retention": "Acknowledged messages are deleted after retention_hours = 72. Unacknowledged "
                "messages move to the dead-letter queue after 14 days.",
                "Tiered storage": "With tiered_storage = true, segments older than 2 hours move to object storage.",
            },
        },
        "queries": [
            ("version", "how long are acknowledged messages kept", "v1", [("v1", "retention_hours = 24")], None),
            (
                "paraphrase",
                "after what age do segments go to object storage",
                "v3",
                [("v3", "segments older than 2 hours move to object storage")],
                None,
            ),
            # Labelled "wrong" until the fresh storage-tiering family added a v1 page that
            # answers it; relabelled after that overlap was found (see BENCHMARKS.md).
            ("version", "tiered storage segment age", "v1", [("v1@storage-tiering", "(default 7 days)")], None),
            (
                "compare",
                "compare tiered storage between v2 and v3",
                None,
                [("v2", "segments older than 6 hours"), ("v3", "segments older than 2 hours")],
                ["v2", "v3"],
            ),
        ],
    },
    {
        "doc": "auth-tokens",
        "sections": {
            "v1": {
                "Access tokens": "Tokens issued by harbor auth issue are valid for 12 hours. Refresh before expiry "
                "with harbor auth refresh."
            },
            "v2": {
                "Access tokens": "Tokens issued by harbor auth issue are valid for 1 hour. Refresh before expiry "
                "with harbor auth refresh. Service accounts may request up to 24 hours with --ttl."
            },
        },
        "queries": [
            ("paraphrase", "how long does a login credential stay valid", "v1", [("v1", "valid for 12 hours")], None),
            (
                "identifier",
                "--ttl service accounts",
                "v2",
                [("v2", "Service accounts may request up to 24 hours")],
                None,
            ),
            ("none", "how do I reset a forgotten dashboard password", None, [], None),
        ],
    },
    {
        "doc": "dead-letter",
        "sections": {
            "v1": {
                "Dead-letter queue": "After dlq_max_deliveries = 5 failed deliveries a message moves to the "
                "dead-letter queue named <queue>.dlq."
            },
            "v2": {
                "Dead-letter queue": "After dlq_max_deliveries = 10 failed deliveries a message moves to the "
                "dead-letter queue named <queue>.dlq. Replay it with harbor dlq replay."
            },
        },
        "queries": [
            ("identifier", "dlq_max_deliveries", "v1", [("v1", "dlq_max_deliveries = 5")], None),
            (
                "paraphrase",
                "how can I resend messages that ended up in the failure queue",
                "v2",
                [("v2", "Replay it with harbor dlq replay.")],
                None,
            ),
            ("wrong", "harbor dlq replay command", "v1", [], None),
        ],
    },
    {
        "doc": "webhooks",
        "sections": {
            "v1": {
                "Webhook signatures": "Each webhook request carries an X-Harbor-Signature header with an HMAC-SHA1 "
                "of the body."
            },
            "v2": {
                "Webhook signatures": "Each webhook request carries an X-Harbor-Signature-256 header with an "
                "HMAC-SHA256 of the body. The SHA1 header is no longer sent."
            },
        },
        "queries": [
            ("identifier", "X-Harbor-Signature-256", "v2", [("v2", "X-Harbor-Signature-256 header")], None),
            (
                "compare",
                "what changed in webhook signing between v1 and v2",
                None,
                [("v1", "HMAC-SHA1 of the body"), ("v2", "HMAC-SHA256 of the body")],
                ["v1", "v2"],
            ),
            ("none", "how many webhook endpoints can a tenant register", None, [], None),
        ],
    },
    {
        "doc": "compaction",
        "sections": {
            "v1": {"Log compaction": "Compaction runs nightly at 02:00 local time and keeps the latest value per key."},
            "v2": {
                "Log compaction": "Compaction runs when a segment is 50 percent dirty and keeps the latest value "
                "per key. The nightly schedule was removed."
            },
        },
        "queries": [
            ("version", "when does compaction run", "v1", [("v1", "nightly at 02:00")], None),
            ("version", "when does compaction run", "v2", [("v2", "50 percent dirty")], None),
            ("none", "what is the maximum key size for compacted topics", None, [], None),
        ],
    },
    {
        "doc": "quotas",
        "sections": {
            "v1": {
                "Publish quotas": "Each tenant may publish 1000 messages per second. Bursts above the quota "
                "receive E4290."
            },
            "v2": {
                "Publish quotas": "Each tenant may publish 2500 messages per second with a burst allowance of "
                "5000. Bursts above the allowance receive E4290."
            },
        },
        "queries": [
            (
                "paraphrase",
                "how many messages per second can one customer send",
                "v1",
                [("v1", "publish 1000 messages per second")],
                None,
            ),
            ("version", "burst allowance", "v2", [("v2", "burst allowance of 5000")], None),
            ("wrong", "burst allowance", "v1", [], None),
        ],
    },
    # --- "fresh" families: written after the held-out results were known and committed
    # before the grounded-evidence rule existed, so that rule could not be tuned to them.
    {
        "doc": "consumer-groups",
        "sections": {
            "v1": {
                "Group membership": "HARBOR_GROUP_SESSION_TIMEOUT sets how long the broker waits for a heartbeat "
                "before removing a consumer from its group. The default is 10 s.",
                "Rebalancing": "Rebalancing stops every consumer in the group until all partitions are reassigned.",
            },
            "v2": {
                "Group membership": "HARBOR_GROUP_SESSION_TIMEOUT sets how long the broker waits for a heartbeat "
                "before removing a consumer from its group. The default is 45 s.",
                "Rebalancing": "Rebalancing is incremental: only the partitions that move to another consumer are "
                "paused.",
            },
        },
        "queries": [
            ("identifier", "HARBOR_GROUP_SESSION_TIMEOUT default", "v1", [("v1", "The default is 10 s.")], None),
            (
                "paraphrase",
                "how long can a consumer go silent before it is dropped",
                "v2",
                [("v2", "The default is 45 s.")],
                None,
            ),
            (
                "compare",
                "how did rebalancing change between v1 and v2",
                None,
                [("v1", "Rebalancing stops every consumer"), ("v2", "Rebalancing is incremental")],
                ["v1", "v2"],
            ),
            ("none", "how many consumer groups can read one topic", None, [], None),
        ],
    },
    {
        "doc": "schema-registry",
        "sections": {
            "v2": {
                "Compatibility": "Producers attach a schema id to each message. The registry checks backward "
                "compatibility only: a new schema must still be readable by consumers built for the previous one."
            },
            "v3": {
                "Compatibility": "Producers attach a schema id to each message. The registry checks backward and "
                "forward compatibility. Set HARBOR_SCHEMA_MODE=full to require both."
            },
        },
        "queries": [
            ("version", "schema compatibility mode setting", "v3", [("v3", "Set HARBOR_SCHEMA_MODE=full")], None),
            ("wrong", "HARBOR_SCHEMA_MODE", "v2", [], None),
            (
                "paraphrase",
                "does the registry refuse a schema that older consumers cannot read",
                "v2",
                [("v2", "checks backward compatibility only")],
                None,
            ),
            ("none", "how do I delete a schema from the registry", None, [], None),
        ],
    },
    {
        "doc": "storage-tiering",
        "sections": {
            "v1": {
                "Tiered storage": "Segments older than HARBOR_TIER_AFTER (default 7 days) are copied to object "
                "storage. The local copy is deleted after the upload is verified."
            },
            "v2": {
                "Tiered storage": "Segments older than HARBOR_TIER_AFTER (default 24 hours) are copied to object "
                "storage. The local copy is deleted after the upload is verified.",
                "Read cache": "Reads of tiered segments are cached on local disk, up to HARBOR_TIER_CACHE_GB "
                "(default 50).",
            },
        },
        "queries": [
            ("identifier", "HARBOR_TIER_CACHE_GB", "v2", [("v2", "HARBOR_TIER_CACHE_GB (default 50)")], None),
            ("wrong", "tiered segment read cache size", "v1", [], None),
            (
                "paraphrase",
                "how old must a segment be before it moves off the broker",
                "v2",
                [("v2", "(default 24 hours)")],
                None,
            ),
            ("none", "which object storage providers are supported", None, [], None),
        ],
    },
    {
        "doc": "audit-log",
        "sections": {
            "v1": {
                "Audit records": "Every admin API call is written to the audit log with the caller, the action and "
                "the result. Audit records are kept for 30 days."
            },
            "v2": {
                "Audit records": "Every admin API call is written to the audit log with the caller, the action and "
                "the result. Audit records are kept for 400 days.",
                "Integrity": "Each record is signed with an Ed25519 key so that tampering can be detected.",
            },
        },
        "queries": [
            ("version", "audit record retention", "v2", [("v2", "Audit records are kept for 400 days.")], None),
            (
                "compare",
                "what changed in audit retention between v1 and v2",
                None,
                [("v1", "Audit records are kept for 30 days."), ("v2", "Audit records are kept for 400 days.")],
                ["v1", "v2"],
            ),
            ("wrong", "audit record signing key", "v1", [], None),
            ("none", "can audit logs be exported to a SIEM", None, [], None),
        ],
    },
    {
        "doc": "replication",
        "sections": {
            "v1": {
                "Replicas": "Each partition is copied to HARBOR_REPLICAS brokers (default 2). A write is "
                "acknowledged when the leader has stored it."
            },
            "v2": {
                "Replicas": "Each partition is copied to HARBOR_REPLICAS brokers (default 3). A write is "
                "acknowledged when a majority of replicas have stored it."
            },
        },
        "queries": [
            ("identifier", "HARBOR_REPLICAS default", "v1", [("v1", "HARBOR_REPLICAS brokers (default 2)")], None),
            (
                "paraphrase",
                "when is a write considered durable",
                "v2",
                [("v2", "a majority of replicas have stored it")],
                None,
            ),
            ("none", "how long does leader election take after a broker crash", None, [], None),
        ],
    },
    {
        "doc": "client-sdk",
        "sections": {
            "v1": {
                "Clients": "The Python and Go clients are supported. Connections time out after "
                "HARBOR_CLIENT_TIMEOUT_MS, default 30000."
            },
            "v2": {
                "Clients": "The Python, Go and Java clients are supported. Connections time out after "
                "HARBOR_CLIENT_TIMEOUT_MS, default 15000."
            },
        },
        "queries": [
            ("version", "client connection timeout default", "v2", [("v2", "default 15000")], None),
            ("wrong", "Java client", "v1", [], None),
            ("none", "is there a Rust client", None, [], None),
        ],
    },
    # --- "probe" families: written before any rule for questions about things the corpus
    # never mentions. Committed before that rule's code, measured once after it.
    {
        "doc": "backup-restore",
        "sections": {
            "v1": {
                "Snapshots": "Run `harbor snapshot create` to copy every partition to the snapshot directory. "
                "Snapshots are full copies; there are no incremental snapshots.",
                "Restore": "Stop the node, then run `harbor snapshot restore <name>`. A restore replaces all local data.",
            },
            "v2": {
                "Snapshots": "Run `harbor snapshot create` to copy every partition to the snapshot directory. "
                "Pass --incremental to copy only segments written since the previous snapshot.",
                "Restore": "Stop the node, then run `harbor snapshot restore <name>`. A restore replaces all local data.",
            },
        },
        "queries": [
            ("version", "how do I take a backup of a node", "v1", [("v1", "harbor snapshot create")], None),
            ("version", "only copy what changed since the last snapshot", "v2", [("v2", "--incremental")], None),
            ("wrong", "incremental snapshot flag", "v1", [], None),
            ("none", "can snapshots be uploaded to Google Cloud Storage", None, [], None),
            ("none", "how do I restore a single topic from a snapshot", None, [], None),
        ],
    },
    {
        "doc": "topic-acl",
        "sections": {
            "v1": {
                "Permissions": "Grant access with `harbor acl add <principal> <topic> read|write`. "
                "Wildcards are not allowed in topic names."
            },
            "v2": {
                "Permissions": "Grant access with `harbor acl add <principal> <topic> read|write`. "
                "A topic name may end in * to match every topic with that prefix."
            },
        },
        "queries": [
            ("version", "give a user write permission on a topic", "v1", [("v1", "harbor acl add")], None),
            ("version", "prefix wildcard in topic access rules", "v2", [("v2", "may end in *")], None),
            ("none", "does Harbor support LDAP group sync", None, [], None),
            ("none", "how do I list which principals can read a topic", None, [], None),
        ],
    },
    {
        "doc": "rebalancing",
        "sections": {
            "v1": {
                "Partition moves": "After adding a broker, run `harbor rebalance start`. Moves are throttled to "
                "HARBOR_REBALANCE_MBPS, default 50 megabytes per second."
            },
            "v2": {
                "Partition moves": "After adding a broker, run `harbor rebalance start`. Moves are throttled to "
                "HARBOR_REBALANCE_MBPS, default 100 megabytes per second. Run `harbor rebalance pause` to stop "
                "moves without losing progress."
            },
        },
        "queries": [
            ("version", "default throttle for moving partitions to a new broker", "v1", [("v1", "default 50")], None),
            ("version", "pause a rebalance", "v2", [("v2", "harbor rebalance pause")], None),
            ("wrong", "pause a rebalance", "v1", [], None),
            ("none", "how are partitions spread across racks", None, [], None),
        ],
    },
    {
        "doc": "encryption-at-rest",
        "sections": {
            "v1": {
                "Disk encryption": "Set HARBOR_DISK_KEY_FILE to a 32-byte key file to encrypt segment files "
                "with AES-256-GCM. The key is read once at startup."
            },
            "v2": {
                "Disk encryption": "Set HARBOR_DISK_KEY_FILE to a 32-byte key file to encrypt segment files "
                "with AES-256-GCM. Send SIGHUP to reload the key without a restart."
            },
        },
        "queries": [
            ("version", "which cipher encrypts data on disk", "v1", [("v1", "AES-256-GCM")], None),
            ("version", "change the disk key without restarting", "v2", [("v2", "SIGHUP")], None),
            ("none", "can the disk key be stored in AWS KMS", None, [], None),
            ("none", "is data in memory encrypted", None, [], None),
        ],
    },
    {
        "doc": "upgrades",
        "sections": {
            "v1": {
                "Rolling upgrade": "Upgrade one broker at a time and wait until `harbor status` reports every "
                "partition in sync before moving to the next."
            },
            "v2": {
                "Rolling upgrade": "Upgrade one broker at a time and wait until `harbor status` reports every "
                "partition in sync before moving to the next. Downgrades to v1 are not supported once v2 "
                "has written data."
            },
        },
        "queries": [
            ("version", "upgrade the cluster without downtime", "v1", [("v1", "one broker at a time")], None),
            (
                "version",
                "can I go back to the previous release after upgrading",
                "v2",
                [("v2", "Downgrades to v1 are not supported")],
                None,
            ),
            ("none", "how long does an upgrade of a 10 broker cluster take", None, [], None),
            ("none", "which Linux distributions are supported", None, [], None),
        ],
    },
    # --- "probe2" families: written before the wording-variant fix to the release-gap rule
    # and before any answerability model was tried. Committed first, measured once after.
    {
        "doc": "connection-pool",
        "sections": {
            "v1": {
                "Pool size": "Each broker keeps at most HARBOR_POOL_MAX client connections, default 500. "
                "Connections idle for 10 minutes are closed."
            },
            "v2": {
                "Pool size": "Each broker keeps at most HARBOR_POOL_MAX client conns, default 2000. "
                "Conns idle for 10 minutes are closed."
            },
        },
        "queries": [
            ("version", "maximum client connections per broker", "v2", [("v2", "default 2000")], None),
            ("version", "how long can a connection sit idle", "v1", [("v1", "idle for 10 minutes")], None),
            ("version", "how long can a connection sit idle", "v2", [("v2", "idle for 10 minutes")], None),
            ("none", "does the pool support TLS session resumption", None, [], None),
            ("none", "how are connections load balanced across brokers", None, [], None),
        ],
    },
    {
        "doc": "message-ttl",
        "sections": {
            "v1": {
                "Expiry": "A message with the ttl header set is dropped once it is older than that many seconds. "
                "Expired messages are not counted in topic metrics."
            },
            "v2": {
                "Expiry": "A message with the time-to-live header set is dropped once it is older than that many "
                "seconds. Expired messages are counted in harbor_expired_total."
            },
        },
        "queries": [
            (
                "version",
                "what happens to a message after its time-to-live",
                "v1",
                [("v1", "is dropped once it is older")],
                None,
            ),
            ("version", "metric for expired messages", "v2", [("v2", "harbor_expired_total")], None),
            ("wrong", "harbor_expired_total", "v1", [], None),
            ("none", "can an expired message be sent to the dead letter queue", None, [], None),
        ],
    },
    {
        "doc": "health-checks",
        "sections": {
            "v1": {
                "Endpoints": "GET /health returns 200 when the broker accepts writes. "
                "Load balancers should poll it every 5 seconds."
            },
            "v2": {
                "Endpoints": "GET /health returns 200 when the broker accepts writes. GET /ready returns 200 only "
                "after every assigned partition has caught up."
            },
        },
        "queries": [
            ("version", "how do I know a broker can take writes", "v1", [("v1", "GET /health returns 200")], None),
            ("version", "readiness endpoint", "v2", [("v2", "GET /ready")], None),
            ("wrong", "readiness endpoint", "v1", [], None),
            ("none", "does the health endpoint report disk usage", None, [], None),
            ("none", "how do I configure a Kubernetes liveness probe", None, [], None),
        ],
    },
    {
        "doc": "log-shipping",
        "sections": {
            "v1": {
                "Broker logs": "Set HARBOR_LOG_FORMAT=json to write one JSON object per line. "
                "Logs rotate at 100 MB and 5 files are kept."
            },
            "v2": {
                "Broker logs": "Set HARBOR_LOG_FORMAT=json to write one JSON object per line. "
                "Logs rotate at 100 MB and 10 files are kept."
            },
        },
        "queries": [
            ("version", "structured log output", "v1", [("v1", "HARBOR_LOG_FORMAT=json")], None),
            ("version", "how many old log files are kept", "v2", [("v2", "10 files are kept")], None),
            ("none", "can logs be sent directly to Elasticsearch", None, [], None),
            ("none", "how do I change the log level at runtime", None, [], None),
        ],
    },
    {
        "doc": "batch-publish",
        "sections": {
            "v1": {
                "Batching": "Producers group messages into batches of up to HARBOR_BATCH_BYTES, default 64 KB. "
                "A batch is sent after 5 ms even if it is not full."
            },
            "v2": {
                "Batching": "Producers group msgs into batches of up to HARBOR_BATCH_BYTES, default 256 KB. "
                "A batch is sent after 5 ms even if it is not full."
            },
        },
        "queries": [
            ("version", "how big can a batch of messages get", "v2", [("v2", "default 256 KB")], None),
            (
                "version",
                "how long does a producer wait before sending a partial batch",
                "v1",
                [("v1", "after 5 ms")],
                None,
            ),
            ("none", "are batches compressed before sending", None, [], None),
            ("none", "what is the maximum size of a single message", None, [], None),
        ],
    },
]

TUNE_FAMILIES = {"retry-policy", "error-codes", "tls", "auth-tokens"}
FRESH_FAMILIES = {"consumer-groups", "schema-registry", "storage-tiering", "audit-log", "replication", "client-sdk"}
PROBE_FAMILIES = {"backup-restore", "topic-acl", "rebalancing", "encryption-at-rest", "upgrades"}
PROBE2_FAMILIES = {"connection-pool", "message-ttl", "health-checks", "log-shipping", "batch-publish"}


def render(doc: str, version: str, sections: dict[str, str]) -> str:
    parts = [f"# Harbor {doc} ({version})", "", "## Overview", BOILER["Overview"], ""]
    for title, text in sections.items():
        parts += [f"## {title}", text, ""]
    parts += ["## Troubleshooting", BOILER["Troubleshooting"], ""]
    return "\n".join(parts)


def main() -> None:
    random.seed(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.md"):
        old.unlink()
    texts: dict[tuple[str, str], str] = {}
    for fam in FAMILIES:
        for version, sections in fam["sections"].items():
            text = render(fam["doc"], version, sections)
            texts[(fam["doc"], version)] = text
            (OUT / f"{fam['doc']}-{version}.md").write_text(text)
    rows = []
    for fam in FAMILIES:
        split = "held"
        for name, members in (
            ("tune", TUNE_FAMILIES),
            ("fresh", FRESH_FAMILIES),
            ("probe", PROBE_FAMILIES),
            ("probe2", PROBE2_FAMILIES),
        ):
            if fam["doc"] in members:
                split = name
        for kind, query, version, judged, pair in fam["queries"]:
            units = []
            for v, quote in judged:
                v, _, doc = v.partition("@")
                doc = doc or fam["doc"]
                assert quote in texts[(doc, v)], (doc, v, quote)
                units.append({"doc": doc, "version": v, "quote": quote})
            rows.append(
                {
                    "family": fam["doc"],
                    "split": split,
                    "kind": kind,
                    "query": query,
                    "version": version,
                    "versions": pair,
                    "relevant": units,
                    "answerable": bool(units),
                }
            )
    random.shuffle(rows)  # fixed seed: order is stable but not grouped by family
    QUERIES.write_text(json.dumps(rows, indent=1) + "\n")
    count = {k: sum(r["split"] == k for r in rows) for k in ("tune", "held", "fresh", "probe", "probe2")}
    print(f"{len(texts)} documents, {len(rows)} queries {count}")


if __name__ == "__main__":
    main()
