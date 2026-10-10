import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta

import httpx

from ..models import Order


class ProviderError(Exception):
    """Only a sanitized error code may cross the service boundary."""

    def __init__(self, code="provider_error"):
        self.code = code
        super().__init__(code)


class Connector:
    def __init__(self, settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.heartbeat: Callable | None = None

    async def request(self, method, url, *, retry=True, **kwargs):
        for attempt in range(3):
            if self.heartbeat:
                self.heartbeat()
            try:
                response = await self.client.request(method, url, timeout=25, **kwargs)
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if not retry or attempt == 2:
                    raise ProviderError("provider_unavailable") from exc
                await asyncio.sleep(2**attempt)
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if retry and attempt < 2:
                    try:
                        delay = min(
                            max(float(response.headers.get("Retry-After", 2**attempt)), 1), 30
                        )
                    except ValueError:
                        delay = 2**attempt
                    await asyncio.sleep(delay)
                    continue
            if response.status_code in (401, 403):
                raise ProviderError("authorization_required")
            if response.is_error or response.is_redirect:
                raise ProviderError("provider_http_error")
            try:
                body = response.json()
            except ValueError as exc:
                raise ProviderError("invalid_provider_response") from exc
            if not isinstance(body, dict):
                raise ProviderError("invalid_provider_response")
            return body
        raise ProviderError("provider_unavailable")

    async def orders(
        self, credentials: dict, start: datetime, end: datetime, save_credentials: Callable
    ) -> AsyncIterator[Order]:
        raise NotImplementedError
        yield  # pragma: no cover


def windows(start: datetime, end: datetime, days: int):
    while start < end:
        stop = min(start + timedelta(days=days), end)
        yield start, stop
        start = stop


def require_list(value):
    if not isinstance(value, list):
        raise ProviderError("invalid_provider_response")
    return value


def require_details(expected_ids, returned, key):
    rows = require_list(returned)
    if {str(row[key]) for row in rows} != set(expected_ids):
        raise ProviderError("incomplete_provider_response")
    return rows
