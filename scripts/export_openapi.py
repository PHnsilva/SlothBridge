"""Export the API contract without production credentials or marketplace access."""

import json
import secrets
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

from slothbridge.api import create_app
from slothbridge.config import Principal, Settings
from slothbridge.models import Platform

with tempfile.TemporaryDirectory() as directory:
    settings = Settings(
        database=str(Path(directory) / "schema.sqlite3"),
        encryption_key=Fernet.generate_key().decode(),
        api_keys={secrets.token_urlsafe(32): Principal("schema", frozenset(Platform))},
    )
    schema = create_app(settings).openapi()
    target = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    target.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
