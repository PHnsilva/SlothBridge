import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from slothbridge.api import create_app
from slothbridge.config import Principal, Settings
from slothbridge.models import Platform


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database=str(tmp_path / "test.sqlite3"),
        encryption_key=Fernet.generate_key().decode(),
        api_keys={
            "a" * 40: Principal("alice", frozenset(Platform)),
            "b" * 40: Principal("bob", frozenset(Platform)),
            "c" * 40: Principal("alice", frozenset({Platform.MERCADO_LIVRE})),
        },
        ml_client_id="123",
        ml_client_secret="test-app-secret",
        shopee_partner_id="456",
        shopee_partner_key="test-partner-key",
    )


@pytest.fixture
def api(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app.state.database


@pytest.fixture
def sample_order():
    from slothbridge.models import Order

    return Order.model_validate(
        {
            "external_id": "123",
            "platform": "mercado_livre",
            "status": "paid",
            "source_status": "paid",
            "currency": "BRL",
            "created_at": "2026-10-01T01:00:00Z",
            "updated_at": "2026-10-01T02:00:00Z",
            "gross_amount": "20.10",
            "items": [
                {
                    "product_id": "MLB123",
                    "sku": "A1",
                    "title": "Produto A",
                    "quantity": 2,
                    "unit_price": "10.05",
                }
            ],
        }
    )
