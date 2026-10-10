import base64
import hashlib
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

from ..models import Item, Order, Platform, Status, money
from .base import Connector, ProviderError, require_list, windows

API = "https://api.mercadolibre.com"


class MercadoLivre(Connector):
    def require_app(self):
        if not self.settings.ml_client_id or not self.settings.ml_client_secret:
            raise ProviderError("app_not_configured")

    def authorization_url(self, state, verifier):
        self.require_app()
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        return "https://auth.mercadolivre.com.br/authorization?" + urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.ml_client_id,
                "redirect_uri": self.settings.callback(Platform.MERCADO_LIVRE),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )

    async def token(self, **fields):
        self.require_app()
        # OAuth codes/rotating refresh tokens are not blindly replayed after a network timeout.
        data = await self.request(
            "POST",
            API + "/oauth/token",
            retry=False,
            data={
                "client_id": self.settings.ml_client_id,
                "client_secret": self.settings.ml_client_secret,
                **fields,
            },
        )
        return {
            "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "expires_at": time.time() + int(data["expires_in"]),
            "account_id": str(data["user_id"]),
        }

    async def exchange(self, code, verifier):
        return await self.token(
            grant_type="authorization_code",
            code=code,
            redirect_uri=self.settings.callback(Platform.MERCADO_LIVRE),
            code_verifier=verifier,
        )

    async def orders(self, credentials, start, end, save_credentials):
        for begin, stop in windows(start, end, 1):
            async for order in self._window(credentials, begin, stop, save_credentials):
                yield order

    async def _window(self, credentials, start, end, save):
        offset = 0
        while True:
            if credentials["expires_at"] < time.time() + 60:
                updated = await self.token(
                    grant_type="refresh_token", refresh_token=credentials["refresh_token"]
                )
                if updated["account_id"] != credentials["account_id"]:
                    raise ProviderError("account_mismatch")
                save(updated)
                credentials.update(updated)
            data = await self.request(
                "GET",
                API + "/orders/search",
                headers={
                    "Authorization": "Bearer " + credentials["access_token"],
                },
                params={
                    "seller": credentials["account_id"],
                    "offset": offset,
                    "limit": 50,
                    "order.date_created.from": start.isoformat(),
                    "order.date_created.to": end.isoformat(),
                    "sort": "date_asc",
                },
            )
            total = int(data["paging"]["total"])
            if total >= 10000:
                if end - start <= timedelta(seconds=1):
                    raise ProviderError("provider_window_overflow")
                mid = start + (end - start) / 2
                async for order in self._window(credentials, start, mid, save):
                    yield order
                async for order in self._window(credentials, mid, end, save):
                    yield order
                return
            rows = require_list(data["results"])
            for row in rows:
                yield normalize(row)
            offset += len(rows)
            if offset >= total:
                return
            if not rows:
                raise ProviderError("incomplete_provider_response")


def normalize(row):
    items = [
        Item(
            product_id=str(i["item"]["id"]),
            variant_id=str(i["item"]["variation_id"]) if i["item"].get("variation_id") else None,
            sku=i["item"].get("seller_sku"),
            title=i["item"]["title"],
            quantity=int(i["quantity"]),
            unit_price=money(i["unit_price"]),
        )
        for i in row["order_items"]
    ]
    source = row["status"]
    status = {
        "paid": Status.PAID,
        "cancelled": Status.CANCELLED,
        "payment_required": Status.PENDING,
        "payment_in_process": Status.PENDING,
        "confirmed": Status.PENDING,
    }.get(source, Status.UNKNOWN)
    return Order(
        external_id=str(row["id"]),
        platform=Platform.MERCADO_LIVRE,
        status=status,
        source_status=source,
        currency=row["currency_id"],
        created_at=datetime.fromisoformat(row["date_created"]),
        updated_at=datetime.fromisoformat(row.get("date_last_updated") or row["last_updated"]),
        gross_amount=sum(i.unit_price * i.quantity for i in items),
        items=items,
    )
