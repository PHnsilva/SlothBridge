import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .models import Order
from .security import Vault, digest

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, platform TEXT NOT NULL,
  account_id TEXT NOT NULL, label TEXT NOT NULL, credentials TEXT NOT NULL,
  last_sync REAL, created_at REAL NOT NULL,
  UNIQUE(tenant_id, platform, account_id)
);
CREATE TABLE IF NOT EXISTS orders (
  tenant_id TEXT NOT NULL, connection_id TEXT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
  external_id TEXT NOT NULL, updated_at TEXT NOT NULL, data TEXT NOT NULL,
  PRIMARY KEY(connection_id, external_id)
);
CREATE INDEX IF NOT EXISTS orders_tenant ON orders(tenant_id, connection_id);
CREATE TABLE IF NOT EXISTS oauth_states (
  state_hash TEXT PRIMARY KEY, platform TEXT NOT NULL, expires_at REAL NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
  connection_id TEXT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
  start TEXT NOT NULL, end TEXT NOT NULL, status TEXT NOT NULL,
  owner TEXT, lease_until REAL, attempts INTEGER NOT NULL DEFAULT 0,
  processed INTEGER NOT NULL DEFAULT 0, error_code TEXT, created_at REAL NOT NULL, finished_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(connection_id)
  WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS rate_limits (key_hash TEXT PRIMARY KEY, window INTEGER, requests INTEGER);
"""


class Database:
    def __init__(self, path: str, vault: Vault):
        self.path, self.vault = path, vault
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.session() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.execute("PRAGMA user_version=1")

    @contextmanager
    def session(self, immediate=False):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            if immediate:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def rate_limit(self, key: str, maximum=120) -> bool:
        window = int(time.time() // 60)
        with self.session(immediate=True) as conn:
            conn.execute(
                "INSERT INTO rate_limits VALUES (?, ?, 1) ON CONFLICT(key_hash) DO UPDATE SET "
                "requests=CASE WHEN window=excluded.window THEN requests+1 ELSE 1 END, window=excluded.window",
                (digest(key), window),
            )
            return (
                conn.execute(
                    "SELECT requests FROM rate_limits WHERE key_hash=?", (digest(key),)
                ).fetchone()[0]
                <= maximum
            )

    def save_state(self, state: str, platform: str, data: dict):
        with self.session() as conn:
            conn.execute("DELETE FROM oauth_states WHERE expires_at < ?", (time.time(),))
            conn.execute(
                "INSERT INTO oauth_states VALUES (?, ?, ?, ?)",
                (digest(state), platform, time.time() + 600, self.vault.encrypt(data)),
            )

    def consume_state(self, state: str, platform: str):
        with self.session(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM oauth_states WHERE state_hash=? AND platform=? AND expires_at>?",
                (digest(state), platform, time.time()),
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM oauth_states WHERE state_hash=?", (digest(state),))
            return self.vault.decrypt(row["data"])

    def save_connection(self, tenant, platform, account, label, credentials):
        with self.session(immediate=True) as conn:
            existing = conn.execute(
                "SELECT id FROM connections WHERE tenant_id=? AND platform=? AND account_id=?",
                (tenant, platform, str(account)),
            ).fetchone()
            cid = existing["id"] if existing else str(uuid.uuid4())
            # Reauthorization cannot race a worker using a rotating refresh token.
            if (
                existing
                and conn.execute(
                    "SELECT 1 FROM jobs WHERE connection_id=? AND status='running'", (cid,)
                ).fetchone()
            ):
                raise ConnectionBusy()
            conn.execute(
                "INSERT INTO connections(id,tenant_id,platform,account_id,label,credentials,created_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label, credentials=excluded.credentials",
                (
                    cid,
                    tenant,
                    platform,
                    str(account),
                    label,
                    self.vault.encrypt(credentials),
                    time.time(),
                ),
            )
            return cid

    def get_connection(self, cid, tenant=None):
        with self.session() as conn:
            row = conn.execute("SELECT * FROM connections WHERE id=?", (cid,)).fetchone()
            if row is None or (tenant is not None and tenant != row["tenant_id"]):
                return None
            result = dict(row)
            result["credentials"] = self.vault.decrypt(result["credentials"])
            return result

    def connections(self, tenant=None):
        with self.session() as conn:
            query = "SELECT id,tenant_id,platform,account_id,label,last_sync,created_at FROM connections"
            return [
                dict(row)
                for row in conn.execute(
                    query + (" WHERE tenant_id=?" if tenant else ""), (tenant,) if tenant else ()
                )
            ]

    def disconnect(self, cid, tenant):
        with self.session(immediate=True) as conn:
            if conn.execute(
                "SELECT 1 FROM jobs WHERE connection_id=? AND tenant_id=? AND status='running'",
                (cid, tenant),
            ).fetchone():
                raise ConnectionBusy()
            conn.execute("DELETE FROM connections WHERE id=? AND tenant_id=?", (cid, tenant))

    def enqueue(self, tenant, cid, start, end):
        with self.session(immediate=True) as conn:
            row = conn.execute(
                "SELECT id FROM jobs WHERE connection_id=? AND status IN ('queued','running')",
                (cid,),
            ).fetchone()
            if row:
                return row["id"]
            jid = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO jobs(id,tenant_id,connection_id,start,end,status,created_at) VALUES(?,?,?,?,?,'queued',?)",
                (jid, tenant, cid, start, end, time.time()),
            )
            return jid

    def get_job(self, jid, tenant):
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE id=? AND tenant_id=?", (jid, tenant)
            ).fetchone()
            return dict(row) if row else None

    def claim(self, enabled):
        with self.session(immediate=True) as conn:
            conn.execute(
                "UPDATE jobs SET status='queued',owner=NULL WHERE status='running' AND lease_until<? AND attempts<3",
                (time.time(),),
            )
            conn.execute(
                "UPDATE jobs SET status='failed',error_code='worker_lost',finished_at=? "
                "WHERE status='running' AND lease_until<? AND attempts>=3",
                (time.time(), time.time()),
            )
            marks = ",".join("?" for _ in enabled)
            row = conn.execute(
                f"SELECT j.* FROM jobs j JOIN connections c ON c.id=j.connection_id WHERE j.status='queued' AND c.platform IN ({marks}) ORDER BY j.created_at LIMIT 1",
                tuple(enabled),
            ).fetchone()
            if not row:
                return None
            owner = str(uuid.uuid4())
            conn.execute(
                "UPDATE jobs SET status='running',owner=?,lease_until=?,attempts=attempts+1 WHERE id=?",
                (owner, time.time() + 180, row["id"]),
            )
            return dict(row) | {"owner": owner}

    def _owns(self, conn, job):
        if not conn.execute(
            "SELECT 1 FROM jobs WHERE id=? AND status='running' AND owner=? AND lease_until>?",
            (job["id"], job["owner"], time.time()),
        ).fetchone():
            raise LeaseLost()

    def heartbeat(self, job):
        with self.session(immediate=True) as conn:
            self._owns(conn, job)
            conn.execute("UPDATE jobs SET lease_until=? WHERE id=?", (time.time() + 180, job["id"]))

    def save_credentials(self, cid, credentials, job):
        with self.session(immediate=True) as conn:
            self._owns(conn, job)
            conn.execute(
                "UPDATE connections SET credentials=? WHERE id=?",
                (self.vault.encrypt(credentials), cid),
            )

    def upsert_order(self, tenant, cid, order: Order, job=None):
        with self.session(immediate=True) as conn:
            if job:
                self._owns(conn, job)
            conn.execute(
                "INSERT INTO orders VALUES(?,?,?,?,?) ON CONFLICT(connection_id,external_id) DO UPDATE "
                "SET updated_at=excluded.updated_at,data=excluded.data WHERE excluded.updated_at>=orders.updated_at",
                (
                    tenant,
                    cid,
                    order.external_id,
                    order.updated_at.isoformat(),
                    order.model_dump_json(),
                ),
            )
            if job:
                conn.execute(
                    "UPDATE jobs SET processed=processed+1,lease_until=? WHERE id=?",
                    (time.time() + 180, job["id"]),
                )

    def finish(self, job, error=None):
        with self.session(immediate=True) as conn:
            self._owns(conn, job)
            now = time.time()
            conn.execute(
                "UPDATE jobs SET status=?,error_code=?,finished_at=? WHERE id=?",
                ("failed" if error else "completed", error, now, job["id"]),
            )
            if not error:
                conn.execute(
                    "UPDATE connections SET last_sync=? WHERE id=?", (now, job["connection_id"])
                )

    def orders(self, tenant, platforms, connection_id=None):
        marks = ",".join("?" for _ in platforms)
        query = (
            f"SELECT o.connection_id,o.data FROM orders o JOIN connections c ON c.id=o.connection_id "
            f"WHERE o.tenant_id=? AND c.platform IN ({marks})"
        )
        params = [tenant, *platforms]
        if connection_id:
            query += " AND c.id=?"
            params.append(connection_id)
        with self.session() as conn:
            for row in conn.execute(query + " ORDER BY o.connection_id,o.external_id", params):
                yield row["connection_id"], Order.model_validate_json(row["data"])


class ConnectionBusy(Exception):
    pass


class LeaseLost(Exception):
    pass
