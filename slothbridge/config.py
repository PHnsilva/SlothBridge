import json
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .models import Platform


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    platforms: frozenset[Platform]


@dataclass
class Settings:
    database: str
    encryption_key: str = field(repr=False)
    api_keys: dict[str, Principal] = field(repr=False)
    enabled: frozenset[Platform] = frozenset(Platform)
    public_url: str = "http://localhost:8000"
    ml_client_id: str = ""
    ml_client_secret: str = field(default="", repr=False)
    shopee_partner_id: str = ""
    shopee_partner_key: str = field(default="", repr=False)
    shopee_sandbox: bool = False
    shein_sandbox: bool = False
    sync_interval: int = 3600
    initial_days: int = 7
    reconciliation_days: int = 30

    def __post_init__(self):
        if not self.enabled:
            raise ValueError("enable at least one platform")
        if not self.api_keys or any(len(key) < 32 for key in self.api_keys):
            raise ValueError("configure API keys with at least 32 characters")
        if any(not p.tenant_id or not p.platforms <= self.enabled for p in self.api_keys.values()):
            raise ValueError("invalid tenant or platform scope")
        url = urlsplit(self.public_url)
        if url.query or url.fragment or url.username or url.path not in ("", "/"):
            raise ValueError("PUBLIC_BASE_URL must be an origin without query or path")
        if url.scheme != "https" and not (
            url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}
        ):
            raise ValueError("PUBLIC_BASE_URL must use HTTPS except on localhost")
        self.public_url = self.public_url.rstrip("/")
        if self.sync_interval < 300 or not 1 <= self.initial_days <= 90:
            raise ValueError("invalid synchronization interval or initial lookback")
        if not 1 <= self.reconciliation_days <= 90:
            raise ValueError("RECONCILIATION_DAYS must be between 1 and 90")

    def callback(self, platform: Platform) -> str:
        return f"{self.public_url}/v1/oauth/{platform}/callback"

    @classmethod
    def from_env(cls):
        enabled = frozenset(
            Platform(v.strip())
            for v in os.getenv("ENABLED_PLATFORMS", "mercado_livre,shopee,shein").split(",")
        )
        keys = {}
        for entry in json.loads(os.environ["API_CLIENTS_JSON"]):
            key = entry["key"]
            if key in keys:
                raise ValueError("duplicate API key")
            keys[key] = Principal(
                entry["tenant_id"],
                frozenset(Platform(v) for v in entry.get("platforms", list(enabled))),
            )
        return cls(
            database=os.getenv("DATABASE_PATH", "./data/slothbridge.sqlite3"),
            encryption_key=os.environ["TOKEN_ENCRYPTION_KEY"],
            api_keys=keys,
            enabled=enabled,
            public_url=os.getenv("PUBLIC_BASE_URL", "http://localhost:8000"),
            ml_client_id=os.getenv("ML_CLIENT_ID", ""),
            ml_client_secret=os.getenv("ML_CLIENT_SECRET", ""),
            shopee_partner_id=os.getenv("SHOPEE_PARTNER_ID", ""),
            shopee_partner_key=os.getenv("SHOPEE_PARTNER_KEY", ""),
            shopee_sandbox=os.getenv("SHOPEE_SANDBOX", "false").lower() == "true",
            shein_sandbox=os.getenv("SHEIN_SANDBOX", "false").lower() == "true",
            sync_interval=int(os.getenv("SYNC_INTERVAL_SECONDS", "3600")),
            initial_days=int(os.getenv("INITIAL_LOOKBACK_DAYS", "7")),
            reconciliation_days=int(os.getenv("RECONCILIATION_DAYS", "30")),
        )
