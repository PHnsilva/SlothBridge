import asyncio
import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime

import httpx
import pytest

from slothbridge.connectors.base import ProviderError
from slothbridge.connectors.mercado_livre import normalize as normalize_ml
from slothbridge.connectors.shein import Shein
from slothbridge.connectors.shein import normalize as normalize_shein
from slothbridge.connectors.shein import sign as shein_sign
from slothbridge.connectors.shopee import Shopee
from slothbridge.connectors.shopee import normalize as normalize_shopee
from slothbridge.connectors.shopee import sign as shopee_sign


def test_shein_official_signature_vector():
    # Public sample vector from SHEIN's signature documentation, not credentials.
    assert shein_sign(
        "B96C15416C9240DF96BAA0BC9B367C6D",
        "6BEC9C4B668B4B14B17EEF106BB98AE5",
        "/open-api/order/purchase-order-info",
        "1740709414000",
        "test1",
    ) == (
        "test1ZDZjYTJjNzg5ZjUzMDdkZTU2N2Y3NzcxN2ZjZjA5OGIxMTRhZWI0MTU1MzQxNjZlNjFkMGQxOTJiYTk1YWNjYQ=="
    )


def test_shopee_signature_shop_and_public():
    expected = hmac.new(
        b"key", b"123/api/v2/order/get_order_list1700000000token456", hashlib.sha256
    ).hexdigest()
    assert (
        shopee_sign("123", "key", "/api/v2/order/get_order_list", 1700000000, "token", "456")
        == expected
    )
    assert shopee_sign("123", "key", "/api/v2/auth/token/get", 1700000000) != expected


def test_zero_price_not_replaced_by_original_price():
    order = normalize_shopee(
        {
            "order_sn": "1",
            "order_status": "COMPLETED",
            "currency": "BRL",
            "create_time": 1,
            "update_time": 2,
            "item_list": [
                {
                    "item_id": 1,
                    "item_name": "Brinde",
                    "model_id": 0,
                    "model_quantity_purchased": 1,
                    "model_discounted_price": 0,
                    "model_original_price": 20,
                }
            ],
        }
    )
    assert order.gross_amount == 0


def test_unknown_status_is_conservative():
    row = {
        "id": 1,
        "status": "future_status",
        "currency_id": "BRL",
        "date_created": "2026-10-01T00:00:00Z",
        "date_last_updated": "2026-10-02T00:00:00Z",
        "order_items": [],
    }
    assert normalize_ml(row).status == "unknown"


def test_shein_timezone_and_entity_quantities():
    order = normalize_shein(
        {
            "orderNo": "1",
            "orderCreateTime": "2026-10-01 08:00:00",
            "orderUpdateTime": "2026-10-02 08:00:00",
            "orderGoodsInfoList": [
                {
                    "skuCode": "SKU1",
                    "goodsId": 1,
                    "goodsTitle": "Camisa",
                    "newGoodsStatus": 5,
                    "sellerCurrencyPrice": "10.25",
                    "orderCurrency": "BRL",
                },
                {
                    "skuCode": "SKU1",
                    "goodsId": 2,
                    "goodsTitle": "Camisa",
                    "newGoodsStatus": 5,
                    "sellerCurrencyPrice": "10.25",
                    "orderCurrency": "BRL",
                },
            ],
        }
    )
    assert order.created_at == datetime(2026, 10, 1, tzinfo=UTC)
    assert order.gross_amount == 20.50 and sum(i.quantity for i in order.items) == 2


def test_shopee_cursor_pagination_and_details(settings):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("get_order_list"):
            cursor = request.url.params["cursor"]
            return httpx.Response(
                200,
                json={
                    "response": {
                        "order_list": [{"order_sn": "2" if cursor else "1"}],
                        "more": not bool(cursor),
                        "next_cursor": "next",
                    }
                },
            )
        order_id = request.url.params["order_sn_list"]
        return httpx.Response(
            200,
            json={
                "response": {
                    "order_list": [
                        {
                            "order_sn": order_id,
                            "currency": "BRL",
                            "order_status": "COMPLETED",
                            "create_time": 1,
                            "update_time": 2,
                            "item_list": [
                                {
                                    "item_id": 1,
                                    "item_name": "A",
                                    "model_quantity_purchased": 1,
                                    "model_discounted_price": 5,
                                }
                            ],
                        }
                    ]
                }
            },
        )

    async def execute():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            c = Shopee(settings, client)
            return [
                o
                async for o in c.orders(
                    {"account_id": "1", "access_token": "test", "expires_at": time.time() + 1000},
                    datetime(2026, 10, 1, tzinfo=UTC),
                    datetime(2026, 10, 2, tzinfo=UTC),
                    lambda c: None,
                )
            ]

    assert [o.external_id for o in asyncio.run(execute())] == ["1", "2"]
    assert all(
        r.url.params["time_range_field"] == "update_time"
        for r in requests
        if r.url.path.endswith("get_order_list")
    )


def test_shein_short_windows_and_signing(settings):
    bodies = []

    def handler(request):
        assert request.headers["x-lt-signature"]
        body = json.loads(request.content)
        bodies.append(body)
        return httpx.Response(200, json={"code": "0", "info": {"count": 0, "orderList": []}})

    async def execute():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            c = Shein(settings, client)
            return [
                o
                async for o in c.orders(
                    {"open_key_id": "key", "secret_key": "secret"},
                    datetime(2026, 10, 1, tzinfo=UTC),
                    datetime(2026, 10, 4, tzinfo=UTC),
                    lambda c: None,
                )
            ]

    assert asyncio.run(execute()) == []
    assert len(bodies) == 3
    assert all(
        datetime.fromisoformat(b["endTime"]) - datetime.fromisoformat(b["startTime"])
        <= __import__("datetime").timedelta(hours=48)
        for b in bodies
    )


def test_provider_errors_do_not_expose_payload(settings):
    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"error": "bad", "message": "secret"})
            )
        ) as client:
            with pytest.raises(ProviderError) as error:
                await Shopee(settings, client).call("/api/v2/auth/token/get")
            assert "secret" not in str(error.value)

    asyncio.run(execute())


def test_shein_signature_encodes_hex_not_raw_digest():
    result = shein_sign("id", "secret", "/path", "1", "abcde")
    assert len(base64.b64decode(result[5:])) == 64
