import logging
from datetime import UTC, datetime, timedelta

from .connectors import build_connector
from .connectors.base import ProviderError
from .db import LeaseLost

logger = logging.getLogger(__name__)


def enqueue_sync(db, settings, connection, start=None, end=None):
    end = end or datetime.now(UTC)
    days = settings.reconciliation_days if connection["last_sync"] else settings.initial_days
    start = start or end - timedelta(days=days)
    return db.enqueue(
        connection["tenant_id"],
        connection["id"],
        start.astimezone(UTC).isoformat(),
        end.astimezone(UTC).isoformat(),
    )


async def run_one(db, settings, client):
    job = db.claim(settings.enabled)
    if job is None:
        return False
    connection = db.get_connection(job["connection_id"])
    connector = build_connector(connection["platform"], settings, client)
    connector.heartbeat = lambda: db.heartbeat(job)
    try:
        async for order in connector.orders(
            connection["credentials"],
            datetime.fromisoformat(job["start"]),
            datetime.fromisoformat(job["end"]),
            lambda credentials: db.save_credentials(connection["id"], credentials, job),
        ):
            db.upsert_order(connection["tenant_id"], connection["id"], order, job)
        db.finish(job)
    except LeaseLost:
        logger.warning("sync lease lost job=%s", job["id"])
    except ProviderError as exc:
        db.finish(job, exc.code)
        logger.warning("sync failed job=%s code=%s", job["id"], exc.code)
    except Exception:
        # Provider payloads may contain secrets and customer data: never log exception bodies.
        db.finish(job, "invalid_provider_response")
        logger.warning("sync failed job=%s code=invalid_provider_response", job["id"])
    return True
