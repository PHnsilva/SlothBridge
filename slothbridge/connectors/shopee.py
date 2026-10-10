import hashlib
import hmac
import time
from datetime import UTC, datetime
from urllib.parse import urlencode

from ..models import Item, Order, Platform, Status, money
from .base import Connector, ProviderError, require_details, require_list, windows


def sign(partner_id, partner_key, path, timestamp, access_token="", shop_id=""):
    data = f"{partner_id}{path}{timestamp}{access_token}{shop_id}"
    return hmac.new(partner_key.encode(), data.encode(), hashlib.sha256).hexdigest()


class Shopee(Connector):
    @property
    def base_url(self):
        return (
            "https://partner.test-stable.shopeemobile.com"
            if self.settings.shopee_sandbox
            else "https://partner.shopeemobile.com"
        )

    def common(self, path, credentials=None):
        if not self.settings.shopee_partner_id or not self.settings.shopee_partner_key:
            raise ProviderError("app_not_configured")
        timestamp = int(time.time())
        c = credentials or {}
        result = {
            "partner_id": int(self.settings.shopee_partner_id),
            "timestamp": timestamp,
            "sign": sign(
                self.settings.shopee_partner_id,
                self.settings.shopee_partner_key,
                path,
                timestamp,
                c.get("access_token", ""),
                c.get("account_id", ""),
            ),
        }
        if credentials:
            result.update(access_token=c["access_token"], shop_id=int(c["account_id"]))
        return result

    def authorization_url(self, state):
        path = "/api/v2/shop/auth_partner"
        callback = self.settings.callback(Platform.SHOPEE) + "?" + urlencode({"state": state})
        return self.base_url + path + "?" + urlencode(self.common(path) | {"redirect": callback})

    async def call(self, path, credentials=None, method="GET", body=None, retry=True, **params):
        data = await self.request(
            method,
            self.base_url + path,
            retry=retry,
            params=self.common(path, credentials) | params,
            **({"json": body} if body is not None else {}),
        )
        if data.get("error"):
            code = (
                "authorization_required"
                if "auth" in str(data["error"]) or "token" in str(data["error"])
                else "provider_error"
            )
            raise ProviderError(code)
        return data

    async def token(self, path, account_id, **fields):
        data = await self.call(
            path,
            method="POST",
            retry=False,
            body={
                "partner_id": int(self.settings.shopee_partner_id),
                "shop_id": int(account_id),
                **fields,
            },
        )
        if "shop_id_list" in data and int(account_id) not in data["shop_id_list"]:
            raise ProviderError("account_mismatch")
        return {
            "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "expires_at": time.time() + int(data["expire_in"]),
            "account_id": str(account_id),
        }

    async def exchange(self, code, account_id):
        return await self.token("/api/v2/auth/token/get", account_id, code=code)

    async def ensure_token(self, credentials, save):
        if credentials["expires_at"] < time.time() + 60:
            updated = await self.token(
                "/api/v2/auth/access_token/get",
                credentials["account_id"],
                refresh_token=credentials["refresh_token"],
            )
            save(updated)
            credentials.update(updated)

    async def orders(self, credentials, start, end, save_credentials):
        for begin, stop in windows(start, end, 14):
            cursor, seen = "", set()
            while True:
                await self.ensure_token(credentials, save_credentials)
                data = await self.call(
                    "/api/v2/order/get_order_list",
                    credentials,
                    time_range_field="update_time",
                    time_from=int(begin.timestamp()),
                    time_to=int(stop.timestamp()),
                    page_size=100,
                    cursor=cursor,
                )
                response = data["response"]
                ids = [str(i["order_sn"]) for i in require_list(response["order_list"])]
                for pos in range(0, len(ids), 50):
                    batch = ids[pos : pos + 50]
                    await self.ensure_token(credentials, save_credentials)
                    details = await self.call(
                        "/api/v2/order/get_order_detail",
                        credentials,
                        order_sn_list=",".join(batch),
                        response_optional_fields="item_list",
                    )
                    for row in require_details(
                        batch, details["response"]["order_list"], "order_sn"
                    ):
                        yield normalize(row)
                if not response["more"]:
                    break
                cursor = response["next_cursor"]
                if not cursor or cursor in seen:
                    raise ProviderError("invalid_provider_pagination")
                seen.add(cursor)


def normalize(row):
    items = [
        Item(
            product_id=str(i["item_id"]),
            variant_id=str(i["model_id"]) if i.get("model_id") else None,
            sku=i.get("model_sku") or i.get("item_sku"),
            title=i["item_name"],
            quantity=int(i["model_quantity_purchased"]),
            unit_price=money(i["model_discounted_price"]),
        )
        for i in row["item_list"]
    ]
    source = row["order_status"]
    status = {
        "UNPAID": Status.PENDING,
        "READY_TO_SHIP": Status.PAID,
        "PROCESSED": Status.PAID,
        "SHIPPED": Status.SHIPPED,
        "TO_CONFIRM_RECEIVE": Status.SHIPPED,
        "COMPLETED": Status.COMPLETED,
        "CANCELLED": Status.CANCELLED,
        "IN_CANCEL": Status.PENDING,
        "TO_RETURN": Status.UNKNOWN,
    }.get(source, Status.UNKNOWN)
    return Order(
        external_id=row["order_sn"],
        platform=Platform.SHOPEE,
        status=status,
        source_status=source,
        currency=row["currency"],
        created_at=datetime.fromtimestamp(row["create_time"], UTC),
        updated_at=datetime.fromtimestamp(row["update_time"], UTC),
        gross_amount=sum(i.unit_price * i.quantity for i in items),
        items=items,
    )
