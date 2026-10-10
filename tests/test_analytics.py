from datetime import timedelta
from decimal import Decimal

from slothbridge.analytics import summarize
from slothbridge.models import Status


def test_exact_decimal_cancelled_and_timezone(sample_order):
    refunded = sample_order.model_copy(update={"external_id": "2", "status": Status.REFUNDED})
    cancelled = sample_order.model_copy(update={"external_id": "3", "status": Status.CANCELLED})
    result = summarize([("store", sample_order), ("store", refunded), ("store", cancelled)])
    assert result["by_platform"][0]["gross_revenue"] == "20.10"
    assert result["by_platform"][0]["excluded_orders"] == 2
    assert result["daily"][0]["date"] == "2026-09-30"
    assert result["top_products"][0]["units"] == 2
    assert result["profit"] is None and result["net_payout"] is None


def test_no_currency_or_store_merging(sample_order):
    usd = sample_order.model_copy(update={"currency": "USD", "gross_amount": Decimal("10.00")})
    result = summarize([("store1", sample_order), ("store2", sample_order), ("store1", usd)])
    assert len(result["by_platform"]) == 2
    assert len(result["top_products"]) == 3


def test_missing_amount_coverage_and_end_exclusive(sample_order):
    missing = sample_order.model_copy(update={"external_id": "2", "gross_amount": None})
    result = summarize([("store", sample_order), ("store", missing)])
    group = result["by_platform"][0]
    assert group["orders_missing_amount"] == 1 and group["revenue_orders"] == 1
    assert group["average_order_value"] == "20.10"
    assert summarize([("store", sample_order)], end=sample_order.created_at)["by_platform"] == []
    assert (
        summarize([("store", sample_order)], start=sample_order.created_at + timedelta(seconds=1))[
            "by_platform"
        ]
        == []
    )
