import argparse
import asyncio
import logging
import time

import httpx

from .config import Settings
from .db import Database
from .security import Vault
from .service import enqueue_sync, run_one


async def work(settings, once=False):
    db = Database(settings.database, Vault(settings.encryption_key))
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
        while True:
            now = time.time()
            for connection in db.connections():
                if connection["platform"] not in settings.enabled:
                    continue
                if (
                    connection["last_sync"] is None
                    or now - connection["last_sync"] >= settings.sync_interval
                ):
                    # Do not hammer a failed connection on every poll; retry at the configured interval.
                    with db.session() as conn:
                        last = conn.execute(
                            "SELECT MAX(created_at) FROM jobs WHERE connection_id=?",
                            (connection["id"],),
                        ).fetchone()[0]
                    if last is None or now - last >= settings.sync_interval:
                        enqueue_sync(db, settings, connection)
            processed = await run_one(db, settings, client)
            if once:
                if not processed:
                    return
            elif not processed:
                await asyncio.sleep(5)


def main():
    parser = argparse.ArgumentParser(description="Durable SlothBridge synchronization worker")
    parser.add_argument(
        "--once", action="store_true", help="schedule due stores, drain the queue and exit"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(work(Settings.from_env(), args.once))


if __name__ == "__main__":
    main()
