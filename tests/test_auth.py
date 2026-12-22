"""API keys: off by default, and with RECALLDB_AUTH=1 the key, not the client, picks the principal."""

from __future__ import annotations

import pytest
from conftest import unique

from recalldb import __main__ as cli
from recalldb import auth


@pytest.fixture
def auth_on(monkeypatch, hash_encoder):
    monkeypatch.setenv("RECALLDB_AUTH", "1")


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def test_local_mode_still_uses_the_principal_header(client, manual):
    r = client.get("/api/me", headers={"X-RecallDB-Principal": "demo"})
    assert r.status_code == 200 and r.json()["auth"] is False
    assert manual in [c["name"] for c in r.json()["collections"]]


def test_requests_without_a_valid_key_are_refused(client, auth_on, manual):
    for headers in ({}, {"X-RecallDB-Principal": "demo"}, bearer("rdb_not-a-real-key"), {"Authorization": "Basic x"}):
        r = client.post("/answer", json={"query": "retry_limit", "collection": manual}, headers=headers)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_the_key_decides_the_principal_and_a_spoofed_header_is_ignored(client, auth_on, manual):
    outsider = auth.create_key(unique("outsider")[:20])
    r = client.get("/api/me", headers={**bearer(outsider), "X-RecallDB-Principal": "demo"})
    assert r.status_code == 200 and r.json()["auth"] is True
    assert manual not in [c["name"] for c in r.json()["collections"]]
    r = client.post(
        "/answer",
        json={"query": "retry_limit", "collection": manual},
        headers={**bearer(outsider), "X-RecallDB-Principal": "demo"},
    )
    assert r.status_code == 404


def test_a_key_for_demo_reads_demo_collections(client, auth_on, manual):
    key = auth.create_key("demo", "test")
    r = client.post("/search", json={"query": "retry_limit", "collection": manual, "mode": "text"}, headers=bearer(key))
    assert r.status_code == 200 and r.json()


def test_revoked_keys_stop_working(client, auth_on, manual):
    key = auth.create_key("demo")
    assert client.get("/api/me", headers=bearer(key)).status_code == 200
    assert auth.revoke_key(key[:12]) == 1
    assert client.get("/api/me", headers=bearer(key)).status_code == 401


def test_page_assets_and_health_stay_public(client, auth_on):
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/healthz").status_code == 200


def test_an_unauthenticated_upload_is_refused_before_it_is_read(client, auth_on):
    r = client.post("/api/upload", files={"file": ("a.md", b"# a\nbody")}, data={"collection": "x"})
    assert r.status_code == 401


def test_only_a_hash_of_the_key_is_stored(database, hash_encoder):
    from recalldb.db import reader

    key = auth.create_key("demo")
    stored = reader().execute("select key_hash, key_prefix from api_keys where key_prefix=%s", (key[:12],)).fetchone()
    assert stored[0] != key and key not in stored[0] and stored[1] == key[:12]


def test_revoke_needs_a_real_prefix(database):
    with pytest.raises(ValueError):
        auth.revoke_key("rdb_")


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "::"])
def test_serve_refuses_a_public_address_without_auth(monkeypatch, capsys, host):
    monkeypatch.delenv("RECALLDB_AUTH", raising=False)
    assert cli.main(["serve", "--host", host]) == 2
    assert "RECALLDB_AUTH=1" in capsys.readouterr().err


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_addresses_need_no_auth(host):
    assert auth.is_loopback(host)


def test_cli_creates_lists_and_revokes_keys(database, capsys):
    assert cli.main(["keys", "create", "--principal", "demo", "--label", "cli"]) == 0
    key = capsys.readouterr().out.strip()
    assert key.startswith("rdb_") and auth.principal_for(key) == "demo"
    assert cli.main(["keys", "list"]) == 0
    assert key[:12] in capsys.readouterr().out
    assert cli.main(["keys", "revoke", key[:12]]) == 0
    assert auth.principal_for(key) is None
