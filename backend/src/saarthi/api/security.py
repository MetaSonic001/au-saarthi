"""Admin authentication, client identity, rate limiting and security headers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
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


# ---- Password sign-in (proof of concept; production uses the bank's SSO) ----
SESSION_COOKIE = "saarthi_admin"
_SAFE = {"GET", "HEAD", "OPTIONS"}


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, *, n: int = 2**15, r: int = 8, p: int = 1) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=128 * 1024 * 1024, dklen=32)
    # "." separators: safe in .env files and shell heredocs (a "$" would be expanded there).
    return f"scrypt.{n}.{r}.{p}.{_b64(salt)}.{_b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.strip().split(".")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p), maxmem=128 * 1024 * 1024, dklen=len(_unb64(dk)))
        return hmac.compare_digest(got, _unb64(dk))
    except (ValueError, TypeError):
        return False


def _session_key(settings: Settings) -> bytes:
    # Derived from the stored hash: changing the password ends every session.
    h = settings.admin_password_hash.get_secret_value() if settings.admin_password_hash else ""
    return hashlib.sha256(b"saarthi-admin-session|" + h.encode()).digest()


def make_session(settings: Settings, user: str) -> tuple[str, str]:
    """Returns (cookie value, session id). The id must also exist server-side (cache) to be accepted."""
    sid = _b64(os.urandom(18))
    exp = int(time.time()) + settings.admin_session_hours * 3600
    body = _b64(f"{user}|{exp}|{sid}".encode())
    sig = _b64(hmac.new(_session_key(settings), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}", sid


def read_session(settings: Settings, cookie: str) -> tuple[str, str] | None:
    """(user, session id) for a valid, unexpired, correctly signed cookie; else None."""
    try:
        body, sig = cookie.split(".", 1)
        want = _b64(hmac.new(_session_key(settings), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, want):
            return None
        user, exp, sid = _unb64(body).decode().split("|")
        if int(exp) < time.time():
            return None
        return user, sid
    except (ValueError, UnicodeDecodeError):
        return None


def authenticate_admin(request: Request, settings: Settings) -> AdminPrincipal:
    """X-Admin-Key (team scripts); a password-sign-in session cookie (proof of concept); or an OIDC bearer token
    from the bank's SSO (production) with the admin group."""
    key = request.headers.get("x-admin-key")
    if key and settings.admin_api_key:
        if hmac.compare_digest(hashlib.sha256(key.encode()).digest(), hashlib.sha256(settings.admin_api_key.get_secret_value().encode()).digest()):
            return AdminPrincipal(sub="admin-key")
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie and settings.admin_password_hash:
        got = read_session(settings, cookie)
        if got:
            # SameSite=Strict already stops cross-site use; a custom header on changes is a second CSRF guard.
            if request.method not in _SAFE and request.headers.get("x-saarthi-admin") != "1":
                raise HTTPException(403, "missing admin request header")
            return AdminPrincipal(sub=got[0], sid=got[1])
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


def address_groups(ip: str) -> tuple[str, str]:
    """(one customer, their network) for an address. An IPv6 customer is handed a whole /64, so each of its 2^64
    addresses is the same customer; counting them one by one would give a single sender endless allowances."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return ip, ""
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    one, net = (32, 24) if a.version == 4 else (64, 48)
    return str(ipaddress.ip_network(f"{a}/{one}", strict=False)), str(ipaddress.ip_network(f"{a}/{net}", strict=False))


_HEALTH_PATHS = frozenset({"/healthz", "/readyz"})


def _origin_ok(request: Request) -> bool:
    """With an origin secret set, only CloudFront (which adds the header) and explicitly allowed local calls get in."""
    settings = getattr(getattr(request.app.state, "rt", None), "settings", None)
    secret = settings.origin_secret.get_secret_value() if settings and settings.origin_secret else ""
    if not secret:
        return True
    if hmac.compare_digest(request.headers.get("x-origin-verify", ""), secret):
        return True
    # Load-balancer and container health probes come from private addresses without the CloudFront header.
    if request.url.path in _HEALTH_PATHS and "x-forwarded-for" not in request.headers:
        return True
    # Only loopback (or explicitly configured bypass CIDRs for local dev) without a proxy hop.
    host = request.client.host if request.client else ""
    if "x-forwarded-for" in request.headers:
        return False
    if host in ("localhost", "testclient"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    raw_cidrs = getattr(settings, "origin_bypass_cidrs", None) or os.environ.get("SAARTHI_ORIGIN_BYPASS_CIDRS", "")
    cidrs = [c.strip() for c in (raw_cidrs.split(",") if isinstance(raw_cidrs, str) else raw_cidrs) if c.strip()]
    for cidr in cidrs:
        try:
            if ip in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if not _origin_ok(request):
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        structlog.contextvars.bind_contextvars(request_id=rid)
        raw_len = request.headers.get("content-length")
        if raw_len is not None:
            try:
                content_length = int(raw_len)
            except ValueError:
                return JSONResponse({"detail": "invalid content-length"}, status_code=400)
            if content_length < 0:
                return JSONResponse({"detail": "invalid content-length"}, status_code=400)
            if content_length > 6_000_000:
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
    """Per-session, (wider) per-IP and per-network windows; `ops.spend.hold_model` guards the site as a whole. `bucket` keeps cheap writes (clicks, feedback) apart from
    questions, so they neither eat the chat allowance nor go unlimited."""
    limit = per_minute or settings.rate_limit_per_minute
    ip, net = address_groups(client_ip(request, settings.trusted_proxies))
    ip_key = hashlib.sha256(ip.encode()).hexdigest()[:24]
    n_ip = await cache.incr_window(f"{bucket}ip:{ip_key}", 60)
    n_sess = await cache.incr_window(f"{bucket}s:{session_id[:64]}", 60) if session_id else 0
    # Per-IP allowance is wider: offices and mobile carriers put many customers behind one address. Questions have
    # their own per-IP numbers (a new session id per request must not lift the limit); cheap writes keep 5x.
    ip_limit = settings.rate_limit_ip_per_minute if not bucket else limit * 5
    over_net = False
    if net and not bucket and settings.rate_limit_net_per_minute > 0:
        over_net = await cache.incr_window(f"net:{hashlib.sha256(net.encode()).hexdigest()[:24]}", 60) > settings.rate_limit_net_per_minute
    if n_ip > ip_limit or n_sess > limit or over_net:
        RATE_LIMITED.inc()
        raise HTTPException(429, "Too many requests. Please wait a moment.", headers={"retry-after": "30"})
    if not bucket and settings.rate_limit_ip_per_day > 0:
        if await cache.incr_window(f"day:ip:{ip_key}", 86400) > settings.rate_limit_ip_per_day:
            RATE_LIMITED.inc()
            raise HTTPException(429, "Daily question limit reached for this network. Please try again tomorrow.", headers={"retry-after": "3600"})
