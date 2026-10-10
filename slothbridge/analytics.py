from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from .models import Status, format_money

ELIGIBLE = {Status.PAID, Status.SHIPPED, Status.COMPLETED}


def in_range(order, start, end):
    return (start is None or order.created_at >= start) and (end is None or order.created_at < end)


def summarize(rows, start=None, end=None, timezone="America/Sao_Paulo"):
    tz = ZoneInfo(timezone)
    groups, daily, products = {}, defaultdict(lambda: Decimal(0)), {}
    for connection_id, order in rows:
        if not in_range(order, start, end):
            continue
        key = (order.platform, order.currency)
        group = groups.setdefault(
            key,
            {
                "platform": order.platform,
                "currency": order.currency,
                "orders": 0,
                "eligible_orders": 0,
                "revenue_orders": 0,
                "excluded_orders": 0,
                "orders_missing_amount": 0,
                "gross": Decimal(0),
                "units": 0,
            },
        )
        group["orders"] += 1
        if order.status not in ELIGIBLE:
            group["excluded_orders"] += 1
            continue
        group["eligible_orders"] += 1
        group["units"] += sum(i.quantity for i in order.items)
        if order.gross_amount is None:
            group["orders_missing_amount"] += 1
        else:
            group["revenue_orders"] += 1
            group["gross"] += order.gross_amount
            date = order.created_at.astimezone(tz).date().isoformat()
            daily[(date, *key)] += order.gross_amount
        for item in order.items:
            # Never merge unrelated marketplace listing ids or different stores.
            pkey = (connection_id, item.product_id, item.variant_id, order.currency)
            product = products.setdefault(
                pkey,
                {
                    "connection_id": connection_id,
                    "platform": order.platform,
                    "product_id": item.product_id,
                    "variant_id": item.variant_id,
                    "sku": item.sku,
                    "title": item.title,
                    "currency": order.currency,
                    "units": 0,
                    "gross": Decimal(0),
                    "missing_prices": 0,
                },
            )
            product["units"] += item.quantity
            if item.unit_price is None:
                product["missing_prices"] += 1
            else:
                product["gross"] += item.unit_price * item.quantity
    result = []
    for group in groups.values():
        amount = group.pop("gross")
        group["gross_revenue"] = format_money(amount)
        group["average_order_value"] = (
            format_money(amount / group["revenue_orders"]) if group["revenue_orders"] else None
        )
        result.append(group)
    ranked = sorted(
        products.values(), key=lambda p: (-p["units"], p["connection_id"], p["product_id"])
    )
    for product in ranked:
        product["gross_revenue"] = format_money(product.pop("gross"))
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "timezone": timezone,
        "revenue_basis": "item_prices_before_fees_excluding_shipping",
        "net_payout": None,
        "profit": None,
        "by_platform": sorted(result, key=lambda g: (g["platform"], g["currency"])),
        "daily": [
            {
                "date": date,
                "platform": platform,
                "currency": currency,
                "gross_revenue": format_money(amount),
            }
            for (date, platform, currency), amount in sorted(daily.items())
        ],
        "top_products": ranked[:100],
    }
