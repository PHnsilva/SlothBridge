from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from slothbridge.api import create_app
from slothbridge.config import Principal
from slothbridge.models import Platform

A = {"Authorization": "Bearer " + "a" * 40}
B = {"Authorization": "Bearer " + "b" * 40}
ML_ONLY = {"Authorization": "Bearer " + "c" * 40}


def test_auth_is_required(api):
    client, _ = api
    for path in ["/v1/orders", "/v1/connections", "/v1/products", "/v1/analytics/summary"]:
        assert client.get(path).status_code == 401
    assert client.get("/health").status_code == 200


def test_body_limit_checks_actual_bytes(api):
    client, _ = api
    for length in ("1", "70000"):
        response = client.post(
            "/v1/connections/shein",
            headers={**A, "Content-Length": length, "Content-Type": "application/json"},
            content=b"x" * 70000,
        )
        assert response.status_code == 413


def test_tenant_and_scope_isolation(api, sample_order):
    client, db = api
    cid = db.save_connection(
        "alice", "mercado_livre", "1", "Loja A", {"access_token": "DO-NOT-LEAK"}
    )
    shein = db.save_connection("alice", "shein", "2", "Loja B", {"secret_key": "SENSITIVE"})
    db.upsert_order("alice", cid, sample_order)
    assert client.get("/v1/orders", headers=A).json()["total"] == 1
    assert client.get("/v1/orders", headers=B).json()["total"] == 0
    assert client.get("/v1/connections", headers=B).json() == []
    assert client.post(f"/v1/connections/{cid}/sync", headers=B, json={}).status_code == 404
    assert client.delete(f"/v1/connections/{cid}", headers=B).status_code == 404
    assert (
        client.get("/v1/analytics/summary", headers=B, params={"connection_id": cid}).status_code
        == 404
    )
    assert client.post(f"/v1/connections/{shein}/sync", headers=ML_ONLY, json={}).status_code == 404
    assert len(client.get("/v1/connections", headers=ML_ONLY).json()) == 1
    assert (
        client.get("/v1/orders", headers=ML_ONLY, params={"platform": "shein"}).status_code == 404
    )
    for path in ["/v1/connections", "/v1/orders", "/v1/analytics/summary"]:
        response = client.get(path, headers=A)
        assert "DO-NOT-LEAK" not in response.text and "SENSITIVE" not in response.text
    assert "DO-NOT-LEAK" not in open(db.path, "rb").read().decode(errors="ignore")


def test_sync_jobs_idempotent_and_private(api):
    client, db = api
    cid = db.save_connection("alice", "mercado_livre", "1", "Loja", {})
    first = client.post(f"/v1/connections/{cid}/sync", headers=A, json={}).json()
    second = client.post(f"/v1/connections/{cid}/sync", headers=A, json={}).json()
    assert first["job_id"] == second["job_id"]
    assert client.get(first["status_url"], headers=B).status_code == 404
    assert client.get(first["status_url"], headers=A).json()["status"] == "queued"
    assert (
        client.post(
            f"/v1/connections/{cid}/sync",
            headers=A,
            json={"start": "2026-01-01T00:00:00Z", "end": "2026-10-01T00:00:00Z"},
        ).status_code
        == 422
    )


def test_validation_does_not_echo_secrets(api):
    client, _ = api
    response = client.post(
        "/v1/connections/shein",
        headers=A,
        json={
            "label": "Loja",
            "open_key_id": "SENSITIVE-OPEN-KEY",
            "secret_key": "SENSITIVE-SECRET",
            "invalid_field": "SENSITIVE-EXTRA",
        },
    )
    assert response.status_code == 422
    assert "SENSITIVE" not in response.text


def test_one_platform_needs_no_other_config(settings):
    settings.enabled = frozenset({Platform.MERCADO_LIVRE})
    settings.api_keys = {"a" * 40: Principal("alice", settings.enabled)}
    settings.shopee_partner_id = settings.shopee_partner_key = ""
    with TestClient(create_app(settings)) as client:
        assert len(client.get("/v1/platforms", headers=A).json()) == 1
        assert (
            client.post(
                "/v1/oauth/mercado_livre/authorize", headers=A, json={"label": "Loja"}
            ).status_code
            == 200
        )
        assert (
            client.post("/v1/oauth/shopee/authorize", headers=A, json={"label": "Loja"}).status_code
            == 404
        )


def test_oauth_pkce_callback_and_replay(settings):
    captured = []

    def handler(request):
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "access_token": "PRIVATE-TOKEN",
                "refresh_token": "PRIVATE-REFRESH",
                "user_id": 1,
                "expires_in": 21600,
            },
        )

    client_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with TestClient(create_app(settings, client_http)) as client:
        result = client.post(
            "/v1/oauth/mercado_livre/authorize", headers=A, json={"label": "Loja"}
        ).json()
        query = parse_qs(urlsplit(result["authorization_url"]).query)
        assert query["code_challenge_method"] == ["S256"]
        params = {"state": query["state"][0], "code": "example-code"}
        response = client.get("/v1/oauth/mercado_livre/callback", params=params)
        assert response.status_code == 200
        assert "PRIVATE" not in response.text
        assert "code_verifier=" in captured[0].content.decode()
        assert client.get("/v1/oauth/mercado_livre/callback", params=params).status_code == 400
        assert client.get("/v1/connections", headers=B).json() == []


def test_shein_connect_checks_authorization(settings):
    def handler(request):
        assert request.headers["x-lt-openKeyId"] == "authorized-key"
        return httpx.Response(200, json={"code": "0", "info": {"count": 0, "orderList": []}})

    with TestClient(
        create_app(settings, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    ) as client:
        r = client.post(
            "/v1/connections/shein",
            headers=A,
            json={
                "label": "Loja",
                "open_key_id": "authorized-key",
                "secret_key": "decrypted-secret",
            },
        )
        assert r.status_code == 201
        assert "secret" not in r.text and "authorized-key" not in r.text
        assert "authorized-key" not in client.get("/v1/connections", headers=A).text


def test_dates_and_timezone(api):
    client, _ = api
    assert (
        client.get(
            "/v1/analytics/summary", headers=A, params={"timezone": "Invalid/Timezone"}
        ).status_code
        == 422
    )
    assert (
        client.get("/v1/orders", headers=A, params={"start": "2026-10-01T00:00:00"}).status_code
        == 422
    )


def test_rate_limit(api):
    client, _ = api
    for _ in range(120):
        assert client.get("/v1/platforms", headers=A).status_code == 200
    assert client.get("/v1/platforms", headers=A).status_code == 429
