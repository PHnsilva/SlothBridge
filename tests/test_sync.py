import asyncio
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from slothbridge.db import ConnectionBusy, Database, LeaseLost
from slothbridge.security import Vault
from slothbridge.service import enqueue_sync, run_one


def test_upsert_deduplicates_and_preserves_newest(settings, sample_order):
    db = Database(settings.database, Vault(settings.encryption_key))
    cid = db.save_connection("alice", "mercado_livre", "1", "Loja", {})
    db.upsert_order("alice", cid, sample_order)
    db.upsert_order("alice", cid, sample_order)
    older = sample_order.model_copy(
        update={
            "updated_at": sample_order.updated_at - timedelta(days=1),
            "gross_amount": Decimal("999"),
        }
    )
    db.upsert_order("alice", cid, older)
    orders = list(db.orders("alice", settings.enabled))
    assert len(orders) == 1 and orders[0][1].gross_amount == sample_order.gross_amount


def test_lease_blocks_concurrent_sync_and_reauth(settings):
    db = Database(settings.database, Vault(settings.encryption_key))
    cid = db.save_connection("alice", "mercado_livre", "1", "Loja", {})
    connection = db.get_connection(cid)
    enqueue_sync(db, settings, connection)
    job = db.claim(settings.enabled)
    assert db.claim(settings.enabled) is None
    with pytest.raises(ConnectionBusy):
        db.save_connection("alice", "mercado_livre", "1", "Loja", {})
    with pytest.raises(ConnectionBusy):
        db.disconnect(cid, "alice")
    with db.session() as c:
        c.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (job["id"],))
    replacement = db.claim(settings.enabled)
    with pytest.raises(LeaseLost):
        db.save_credentials(cid, {"secret": "stale"}, job)
    db.finish(replacement)


def test_worker_refresh_persist_and_idempotence(settings):
    db = Database(settings.database, Vault(settings.encryption_key))
    cid = db.save_connection(
        "alice",
        "mercado_livre",
        "1",
        "Loja",
        {"account_id": "1", "access_token": "old", "refresh_token": "refresh1", "expires_at": 0},
    )
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "new",
                    "refresh_token": "refresh2",
                    "user_id": 1,
                    "expires_in": 21600,
                },
            )
        assert request.headers["Authorization"] == "Bearer new"
        return httpx.Response(
            200,
            json={
                "paging": {"total": 1},
                "results": [
                    {
                        "id": 1,
                        "status": "paid",
                        "currency_id": "BRL",
                        "date_created": "2026-10-01T00:00:00Z",
                        "date_last_updated": "2026-10-02T00:00:00Z",
                        "order_items": [
                            {
                                "item": {"id": "MLB1", "title": "Produto"},
                                "quantity": 2,
                                "unit_price": 0.1,
                            }
                        ],
                    }
                ],
            },
        )

    async def execute():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for _ in range(2):
                enqueue_sync(
                    db,
                    settings,
                    db.get_connection(cid),
                    datetime(2026, 10, 1, tzinfo=UTC),
                    datetime(2026, 10, 2, tzinfo=UTC),
                )
                assert await run_one(db, settings, client)

    asyncio.run(execute())
    assert db.get_connection(cid)["credentials"]["refresh_token"] == "refresh2"
    assert len([r for r in requests if r.url.path == "/oauth/token"]) == 1
    assert len(list(db.orders("alice", settings.enabled))) == 1
    assert db.get_connection(cid)["last_sync"] <= time.time()


def test_failure_does_not_mark_connection_synced(settings):
    db = Database(settings.database, Vault(settings.encryption_key))
    cid = db.save_connection(
        "alice",
        "mercado_livre",
        "1",
        "Loja",
        {
            "account_id": "1",
            "access_token": "secret",
            "refresh_token": "secret",
            "expires_at": time.time() + 1000,
        },
    )
    jid = enqueue_sync(db, settings, db.get_connection(cid))

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"error": "PRIVATE"}))
        ) as client:
            await run_one(db, settings, client)

    asyncio.run(execute())
    assert db.get_connection(cid)["last_sync"] is None
    assert db.get_job(jid, "alice")["error_code"] == "authorization_required"
