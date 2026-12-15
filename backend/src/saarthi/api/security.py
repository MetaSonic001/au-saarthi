"""Admin authentication, client identity, rate limiting and security headers."""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from typing import Any

import jwt
import structlog
from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from saarthi.config import Settings
from saarthi.ops.metrics import RATE_LIMITED

log = structlog.get_logger(__name__)


class AdminPrincipal(dict):
    @property
    def name(self) -> str:
        return str(self.get("email") or self.get("sub") or "admin")


_JWKS: dict[str, tuple[float, Any]] = {}


def _jwks_client(issuer: str) -> jwt.PyJWKClient:
    cached = _JWKS.get(issuer)
    if cached and time.monotonic() - cached[0] < 3600:
        return cached[1]
    client = jwt.PyJWKClient(f"{issuer.rstrip('/')}/.well-known/jwks.json")
    _JWKS[issuer] = (time.monotonic(), client)
    return client


def authenticate_admin(request: Request, settings: Settings) -> AdminPrincipal:
    """Local: X-Admin-Key. Production: OIDC bearer token (e.g. Cognito / AU's IdP) with the admin group."""
    key = request.headers.get("x-admin-key")
    if key and settings.admin_api_key:
        if hmac.compare_digest(hashlib.sha256(key.encode()).digest(), hashlib.sha256(settings.admin_api_key.get_secret_value().encode()).digest()):
            return AdminPrincipal(sub="admin-key")
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer ") and settings.admin_oidc_issuer:
        token = auth.split(" ", 1)[1]
        try:
            signing_key = _jwks_client(settings.admin_oidc_issuer).get_signing_key_from_jwt(token)
            claims = jwt.decode(token, signing_key.key, algorithms=["RS256"], audience=settings.admin_oidc_audience, issuer=settings.admin_oidc_issuer)
        except jwt.PyJWTError as exc:
            raise HTTPException(401, "invalid token") from exc
        groups = claims.get("cognito:groups") or claims.get("groups") or []
        if "saarthi-admin" not in groups:
            raise HTTPException(403, "not an admin")
        return AdminPrincipal(claims)
    raise HTTPException(401, "admin authentication required")


def client_ip(request: Request, trusted_proxies: int) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff and trusted_proxies > 0:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[max(0, len(parts) - trusted_proxies)]
    return request.client.host if request.client else "unknown"


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        structlog.contextvars.bind_contextvars(request_id=rid)
        if int(request.headers.get("content-length") or 0) > 6_000_000:
            return JSONResponse({"detail": "payload too large"}, status_code=413)
        try:
            response: Response = await call_next(request)
        finally:
            structlog.contextvars.unbind_contextvars("request_id")
        response.headers["x-request-id"] = rid
        response.headers.setdefault("x-content-type-options", "nosniff")
        response.headers.setdefault("referrer-policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("permissions-policy", "camera=(), geolocation=(), microphone=(self)")
        path = request.url.path
        if path.startswith("/v1/admin") or path.startswith("/admin") or path.endswith("/admin.html"):
            response.headers.setdefault("x-frame-options", "DENY")
            response.headers.setdefault("cache-control", "no-store")
        if path.endswith("/admin.html"):
            # The console runs only its own script and talks only to this API and the bank's IdP token endpoint.
            idp = _idp_origin(request)
            response.headers.setdefault(
                "content-security-policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                f"connect-src 'self'{' ' + idp if idp else ''}; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            )
        return response


def _idp_origin(request: Request) -> str:
    from urllib.parse import urlparse

    from saarthi.api.public import _OIDC_CACHE

    s = request.app.state.rt.settings
    cfg = _OIDC_CACHE.get(s.admin_oidc_issuer or "")
    if not cfg:
        return ""
    u = urlparse(cfg["token_endpoint"])
    return f"{u.scheme}://{u.netloc}"


async def rate_limit(request: Request, cache: Any, settings: Settings, session_id: str = "", *, bucket: str = "", per_minute: int | None = None) -> None:
    """Per-session and (5x wider) per-IP windows. `bucket` keeps cheap writes (clicks, feedback) apart from
    questions, so they neither eat the chat allowance nor go unlimited."""
    limit = per_minute or settings.rate_limit_per_minute
    ip = client_ip(request, settings.trusted_proxies)
    ip_key = hashlib.sha256(ip.encode()).hexdigest()[:24]
    n_ip = await cache.incr_window(f"{bucket}ip:{ip_key}", 60)
    n_sess = await cache.incr_window(f"{bucket}s:{session_id[:64]}", 60) if session_id else 0
    # Per-IP allowance is wider: offices and mobile carriers put many customers behind one address.
    if n_ip > limit * 5 or n_sess > limit:
        RATE_LIMITED.inc()
        raise HTTPException(429, "Too many requests. Please wait a moment.", headers={"retry-after": "30"})
