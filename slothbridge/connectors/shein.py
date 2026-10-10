import base64
import hashlib
import hmac
import secrets
import string
import time
from datetime import datetime, timedelta, timezone

from ..models import Item, Order, Platform, Status, money
from .base import Connector, ProviderError, require_details, require_list, windows

BEIJING = timezone(timedelta(hours=8))


def sign(open_key_id, secret_key, path, timestamp, nonce=None):
    nonce = nonce or "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(5))
    value = f"{open_key_id}&{timestamp}&{path}"
    hex_digest = hmac.new((secret_key + nonce).encode(), value.encode(), hashlib.sha256).hexdigest()
    return nonce + base64.b64encode(hex_digest.encode()).decode()


def provider_date(value):
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=BEIJING) if dt.tzinfo is None else dt


class Shein(Connector):
    @property
    def base_url(self):
        return (
            "https://openapi-test01.sheincorp.cn"
            if self.settings.shein_sandbox
            else "https://openapi.sheincorp.com"
        )

    async def call(self, path, credentials, body):
        timestamp = str(int(time.time() * 1000))
        data = await self.request(
            "POST",
            self.base_url + path,
            json=body,
            headers={
                "x-lt-openKeyId": credentials["open_key_id"],
                "x-lt-timestamp": timestamp,
                "x-lt-signature": sign(
                    credentials["open_key_id"], credentials["secret_key"], path, timestamp
                ),
                "Content-Type": "application/json;charset=UTF-8",
                "language": "en",
            },
        )
        if str(data.get("code")) != "0":
            raise ProviderError("provider_error")
        return data["info"]

    async def verify(self, credentials):
        end = datetime.now(BEIJING)
        await self.list_page(credentials, end - timedelta(minutes=1), end, 1)

    async def list_page(self, credentials, begin, stop, page):
        return await self.call(
            "/open-api/order/order-list",
            credentials,
            {
                "queryType": 2,
                "startTime": begin.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                "endTime": stop.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                "page": page,
                "pageSize": 30,
            },
        )

    async def orders(self, credentials, start, end, save_credentials):
        # 24h windows stay below SHEIN's 48h restriction.
        for begin, stop in windows(start, end, 1):
            async for order in self._window(credentials, begin, stop):
                yield order

    async def _window(self, credentials, begin, stop):
        page, processed = 1, 0
        while True:
            data = await self.list_page(credentials, begin, stop, page)
            count = int(data["count"])
            if count >= 10000:
                if stop - begin <= timedelta(seconds=2):
                    raise ProviderError("provider_window_overflow")
                mid = begin + (stop - begin) / 2
                async for order in self._window(credentials, begin, mid):
                    yield order
                async for order in self._window(credentials, mid, stop):
                    yield order
                return
            ids = [str(i["orderNo"]) for i in require_list(data["orderList"])]
            if ids:
                details = await self.call(
                    "/open-api/order/order-detail", credentials, {"orderNoList": ids}
                )
                for row in require_details(ids, details, "orderNo"):
                    yield normalize(row)
            processed += len(ids)
            if processed >= count:
                return
            if not ids:
                raise ProviderError("incomplete_provider_response")
            page += 1


def normalize(row):
    goods = require_list(row["orderGoodsInfoList"])
    if not goods:
        raise ProviderError("incomplete_provider_response")
    # Each goodsId is a physical order entity, not a SKU quantity counter.
    items = [
        Item(
            product_id=str(i.get("spuId") or i["skuCode"]),
            variant_id=str(i["skuCode"]),
            sku=i.get("supplierSku"),
            title=i.get("goodsTitle") or str(i["skuCode"]),
            quantity=1,
            unit_price=money(i["sellerCurrencyPrice"])
            if i.get("sellerCurrencyPrice") is not None
            else None,
        )
        for i in goods
    ]
    currencies = {i["orderCurrency"] for i in goods}
    if len(currencies) != 1:
        raise ProviderError("mixed_order_currencies")
    states = {str(i["newGoodsStatus"]) for i in goods}
    source = next(iter(states)) if len(states) == 1 else "mixed"
    status = {
        "1": Status.PAID,
        "2": Status.PAID,
        "3": Status.PAID,
        "4": Status.SHIPPED,
        "5": Status.COMPLETED,
        "6": Status.REFUNDED,
    }.get(source, Status.UNKNOWN)
    amount = (
        sum(i.unit_price for i in items) if all(i.unit_price is not None for i in items) else None
    )
    return Order(
        external_id=row["orderNo"],
        platform=Platform.SHEIN,
        status=status,
        source_status=source,
        currency=next(iter(currencies)),
        created_at=provider_date(row["orderCreateTime"]),
        updated_at=provider_date(row["orderUpdateTime"]),
        gross_amount=amount,
        items=items,
    )
