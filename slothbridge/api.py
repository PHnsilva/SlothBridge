import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import __version__
from .analytics import in_range, summarize
from .config import Principal, Settings
from .connectors import build_connector
from .connectors.base import ProviderError
from .db import ConnectionBusy, Database
from .models import AuthorizeRequest, Platform, SheinConnectionRequest, SyncRequest
from .security import Vault, authenticate, digest
from .service import enqueue_sync


def create_app(settings: Settings | None = None, http_client: httpx.AsyncClient | None = None):
    settings = settings or Settings.from_env()
    db = Database(settings.database, Vault(settings.encryption_key))
    client = http_client or httpx.AsyncClient(follow_redirects=False, trust_env=False)

    @asynccontextmanager
    async def lifespan(app):
        yield
        if http_client is None:
            await client.aclose()

    app = FastAPI(
        title="SlothBridge",
        version=__version__,
        lifespan=lifespan,
        description="Independent marketplace sales API. Every bearer key is bound to a tenant and optional platform scopes.",
    )
    app.state.database = db
    app.state.settings = settings
    security = HTTPBearer(auto_error=False)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI's default 422 includes the submitted input, which can contain credentials.
        errors = [{k: error[k] for k in ("loc", "msg", "type")} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.exception_handler(ProviderError)
    async def provider_error(request, exc):
        return JSONResponse(
            status_code=503 if exc.code == "app_not_configured" else 502,
            content={"error": exc.code},
        )

    @app.exception_handler(ConnectionBusy)
    async def connection_busy(request, exc):
        return JSONResponse(status_code=409, content={"error": "connection_sync_in_progress"})

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH"}:
            try:
                length = int(request.headers.get("content-length", "-1"))
            except ValueError:
                length = -1
            if length < 0 or length > 65536:
                return JSONResponse(status_code=413, content={"error": "request_body_limit_64kb"})
            # Enforce the limit on received bytes, even if Content-Length is incorrect.
            chunks, received = [], 0
            async for chunk in request.stream():
                received += len(chunk)
                if received > 65536:
                    return JSONResponse(
                        status_code=413, content={"error": "request_body_limit_64kb"}
                    )
                chunks.append(chunk)
            request._body = b"".join(chunks)
        try:
            response = await call_next(request)
        except Exception:
            return JSONResponse(status_code=500, content={"error": "internal_error"})
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def principal(credentials: HTTPAuthorizationCredentials | None = Depends(security)):
        p = authenticate(credentials.credentials, settings.api_keys) if credentials else None
        if p is None:
            raise HTTPException(401, "invalid_api_key", headers={"WWW-Authenticate": "Bearer"})
        if not db.rate_limit(credentials.credentials):
            raise HTTPException(429, "rate_limit_exceeded", headers={"Retry-After": "60"})
        return p

    def allowed(p, platform):
        if platform not in settings.enabled or platform not in p.platforms:
            raise HTTPException(404, "platform_not_available")

    def connection_for(p, cid):
        c = db.get_connection(cid, p.tenant_id)
        if c is None or c["platform"] not in p.platforms or c["platform"] not in settings.enabled:
            raise HTTPException(404, "connection_not_found")
        return c

    def scope(p, platform, connection_id):
        if platform:
            allowed(p, platform)
        if connection_id:
            c = connection_for(p, connection_id)
            if platform and c["platform"] != platform:
                raise HTTPException(400, "connection_platform_mismatch")
        return {platform} if platform else p.platforms & settings.enabled

    def dates(start, end):
        if any(dt is not None and dt.tzinfo is None for dt in (start, end)):
            raise HTTPException(422, "timestamps_require_timezone")
        if start and end and (start >= end or end - start > timedelta(days=90)):
            raise HTTPException(422, "invalid_date_range_maximum_90_days")

    @app.get("/health", tags=["service"])
    def health():
        with db.session() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "version": __version__}

    @app.get("/v1/platforms", tags=["configuration"])
    def platforms(p: Principal = Depends(principal)):
        configured = {
            Platform.MERCADO_LIVRE: bool(settings.ml_client_id and settings.ml_client_secret),
            Platform.SHOPEE: bool(settings.shopee_partner_id and settings.shopee_partner_key),
            Platform.SHEIN: True,
        }
        return [
            {
                "id": platform,
                "app_configured": configured[platform],
                "connection_method": "seller_keys"
                if platform == Platform.SHEIN
                else "authorization_code",
            }
            for platform in sorted(p.platforms & settings.enabled)
        ]

    @app.post("/v1/oauth/{platform}/authorize", tags=["connections"])
    async def authorize(
        platform: Platform,
        body: AuthorizeRequest,
        credentials: HTTPAuthorizationCredentials = Depends(security),
        p: Principal = Depends(principal),
    ):
        allowed(p, platform)
        if platform == Platform.SHEIN:
            raise HTTPException(400, "use_shein_connection_endpoint_with_authorized_seller_keys")
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        connector = build_connector(platform, settings, client)
        url = (
            connector.authorization_url(state, verifier)
            if platform == Platform.MERCADO_LIVRE
            else connector.authorization_url(state)
        )
        db.save_state(
            state,
            platform,
            {
                "tenant_id": p.tenant_id,
                "label": body.label,
                "verifier": verifier,
                "key_hash": digest(credentials.credentials),
            },
        )
        return {"authorization_url": url, "expires_in": 600}

    @app.get("/v1/oauth/{platform}/callback", tags=["connections"])
    async def callback(
        platform: Platform,
        state: str = Query(min_length=20, max_length=200),
        code: str = Query(min_length=1, max_length=2048),
        shop_id: int | None = Query(default=None, ge=1),
    ):
        if platform not in settings.enabled or platform == Platform.SHEIN:
            raise HTTPException(404, "platform_not_available")
        data = db.consume_state(state, platform)
        if data is None:
            raise HTTPException(400, "invalid_expired_or_replayed_state")
        p = next((v for k, v in settings.api_keys.items() if digest(k) == data["key_hash"]), None)
        if p is None or platform not in p.platforms:
            raise HTTPException(400, "authorization_request_revoked")
        connector = build_connector(platform, settings, client)
        if platform == Platform.MERCADO_LIVRE:
            tokens = await connector.exchange(code, data["verifier"])
        else:
            if shop_id is None:
                raise HTTPException(422, "shop_id_required")
            tokens = await connector.exchange(code, str(shop_id))
        cid = db.save_connection(
            data["tenant_id"], platform, tokens["account_id"], data["label"], tokens
        )
        return {"connection_id": cid, "platform": platform, "connected": True}

    @app.post("/v1/connections/shein", status_code=201, tags=["connections"])
    async def connect_shein(body: SheinConnectionRequest, p: Principal = Depends(principal)):
        allowed(p, Platform.SHEIN)
        keys = {
            "open_key_id": body.open_key_id.get_secret_value(),
            "secret_key": body.secret_key.get_secret_value(),
        }
        await build_connector(Platform.SHEIN, settings, client).verify(keys)
        cid = db.save_connection(
            p.tenant_id, Platform.SHEIN, digest(keys["open_key_id"]), body.label, keys
        )
        return {"connection_id": cid, "platform": Platform.SHEIN, "connected": True}

    @app.get("/v1/connections", tags=["connections"])
    def list_connections(p: Principal = Depends(principal)):
        return [
            {k: v for k, v in c.items() if k != "tenant_id"}
            for c in db.connections(p.tenant_id)
            if c["platform"] in p.platforms and c["platform"] in settings.enabled
        ]

    @app.delete("/v1/connections/{connection_id}", status_code=204, tags=["connections"])
    def disconnect(connection_id: str, p: Principal = Depends(principal)):
        connection_for(p, connection_id)
        db.disconnect(connection_id, p.tenant_id)

    @app.post("/v1/connections/{connection_id}/sync", status_code=202, tags=["synchronization"])
    def sync(connection_id: str, body: SyncRequest, p: Principal = Depends(principal)):
        c = connection_for(p, connection_id)
        jid = enqueue_sync(db, settings, c, body.start, body.end)
        return {"job_id": jid, "status_url": f"/v1/sync-jobs/{jid}"}

    @app.get("/v1/sync-jobs/{job_id}", tags=["synchronization"])
    def job(job_id: str, p: Principal = Depends(principal)):
        result = db.get_job(job_id, p.tenant_id)
        if result is None:
            raise HTTPException(404, "job_not_found")
        connection_for(p, result["connection_id"])
        return {k: v for k, v in result.items() if k not in {"tenant_id", "owner", "lease_until"}}

    @app.get("/v1/orders", tags=["sales"])
    def orders(
        platform: Platform | None = None,
        connection_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        p: Principal = Depends(principal),
    ):
        dates(start, end)
        selected = scope(p, platform, connection_id)
        items, count = [], 0
        for cid, order in db.orders(p.tenant_id, selected, connection_id):
            if in_range(order, start, end):
                if offset <= count < offset + limit:
                    items.append({"connection_id": cid, **order.model_dump(mode="json")})
                count += 1
        return {"items": items, "total": count, "limit": limit, "offset": offset}

    @app.get("/v1/analytics/summary", tags=["analytics"])
    def analytics(
        platform: Platform | None = None,
        connection_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        timezone: str = "America/Sao_Paulo",
        p: Principal = Depends(principal),
    ):
        dates(start, end)
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise HTTPException(422, "invalid_timezone") from exc
        selected = scope(p, platform, connection_id)
        return summarize(db.orders(p.tenant_id, selected, connection_id), start, end, timezone)

    @app.get("/v1/products", tags=["sales"])
    def products(
        platform: Platform | None = None,
        connection_id: str | None = None,
        p: Principal = Depends(principal),
    ):
        selected = scope(p, platform, connection_id)
        seen = {}
        for cid, order in db.orders(p.tenant_id, selected, connection_id):
            for item in order.items:
                key = (cid, item.product_id, item.variant_id)
                entry = {
                    "connection_id": cid,
                    "platform": order.platform,
                    "product_id": item.product_id,
                    "variant_id": item.variant_id,
                    "sku": item.sku,
                    "title": item.title,
                    "last_seen_at": order.updated_at.isoformat(),
                }
                if key not in seen or entry["last_seen_at"] >= seen[key]["last_seen_at"]:
                    seen[key] = entry
        return {"source": "synchronized_order_items", "items": list(seen.values())}

    return app
