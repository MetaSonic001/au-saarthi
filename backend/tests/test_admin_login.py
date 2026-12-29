"""Admin console password sign-in (proof of concept): sessions, lockout, CSRF guard, /metrics protection."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from saarthi.api.app import create_app
from saarthi.api.security import SESSION_COOKIE, hash_password, verify_password
from saarthi.providers.llm import FakeLLM
from saarthi.runtime import build_runtime
from tests.conftest import make_settings

PW = "Correct-Horse-Battery-Staple-42"


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    s = make_settings(tmp_path, admin_password_hash=hash_password(PW, n=2**10))
    rt = await build_runtime(s, llm=FakeLLM())
    app = create_app(s, runtime=rt)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c
    await rt.aclose()


async def login(c: httpx.AsyncClient, user: str = "au-admin", pw: str = PW, ip: str = "203.0.113.5") -> httpx.Response:
    return await c.post("/v1/admin/login", json={"username": user, "password": pw}, headers={"x-forwarded-for": ip})


def test_hash_roundtrip_and_env_safe() -> None:
    h = hash_password(PW, n=2**10)
    assert "$" not in h and h.startswith("scrypt.")
    assert verify_password(PW, h) and not verify_password(PW + "x", h)
    assert not verify_password(PW, "garbage") and not verify_password(PW, "")


async def test_sign_in_session_and_sign_out(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/admin/overview")).status_code == 401
    assert (await client.get("/v1/admin/session")).json() == {"password_login": True, "signed_in": False}
    r = await login(client)
    assert r.status_code == 200
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=strict" in set_cookie and "path=/v1/admin" in set_cookie
    assert (await client.get("/v1/admin/overview")).status_code == 200
    assert (await client.get("/v1/admin/session")).json()["signed_in"] is True
    # Sign-in and sign-out are audited.
    audit = (await client.get("/v1/admin/audit")).json()
    assert any(a["action"] == "admin.login" for a in audit)
    # Changes need the console's header (CSRF guard) on top of SameSite=Strict.
    assert (await client.post("/v1/admin/judge", json={})).status_code == 403
    # Sign-out ends the session on the server, even if someone kept a copy of the cookie.
    stolen = client.cookies.get(SESSION_COOKIE)
    assert (await client.post("/v1/admin/logout", headers={"x-saarthi-admin": "1"})).status_code == 200
    client.cookies.set(SESSION_COOKIE, stolen, domain="test.local", path="/v1/admin")
    assert (await client.get("/v1/admin/overview")).status_code == 401


async def test_wrong_credentials_and_lockout(client: httpx.AsyncClient) -> None:
    assert (await login(client, pw="wrong")).status_code == 401
    assert (await login(client, user="admin")).status_code == 401
    # Per-minute limit (5) kicks in before the 10-failure lockout from one address.
    codes = [(await login(client, pw="wrong")).status_code for _ in range(12)]
    assert 429 in codes
    # Another address is unaffected.
    assert (await login(client, ip="198.51.100.9")).status_code == 200


async def test_lockout_after_ten_failures(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import saarthi.api.admin as admin_mod

    monkeypatch.setattr(admin_mod, "_LOGIN_PER_MIN", 1000)
    for _ in range(10):
        assert (await login(client, pw="wrong", ip="192.0.2.7")).status_code == 401
    r = await login(client, ip="192.0.2.7")  # even the right password is refused while locked
    assert r.status_code == 429 and "15 minutes" in r.json()["detail"]


async def test_forged_cookie_rejected(client: httpx.AsyncClient) -> None:
    client.cookies.set(SESSION_COOKIE, "YXUtYWRtaW58OTk5OTk5OTk5OXxhYmM.forged", domain="test.local", path="/v1/admin")
    assert (await client.get("/v1/admin/overview")).status_code == 401


async def test_metrics_admin_only_through_proxy(client: httpx.AsyncClient) -> None:
    assert (await client.get("/metrics")).status_code == 200  # a scraper on the server itself
    assert (await client.get("/metrics", headers={"x-forwarded-for": "203.0.113.5"})).status_code == 401
    ok = await client.get("/metrics", headers={"x-forwarded-for": "203.0.113.5", "x-admin-key": "test-admin-key"})
    assert ok.status_code == 200


async def test_password_login_off_without_hash(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    rt = await build_runtime(s, llm=FakeLLM())
    app = create_app(s, runtime=rt)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            assert (await c.post("/v1/admin/login", json={"username": "au-admin", "password": PW})).status_code == 404
            assert (await c.get("/v1/admin/session")).json()["password_login"] is False
    await rt.aclose()


async def test_pulse_moves_only_when_something_happened(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/admin/pulse")).status_code == 401
    await login(client)
    first = (await client.get("/v1/admin/pulse")).json()
    assert (await client.get("/v1/admin/pulse")).json() == first  # asking does not itself count as news
    await client.post("/v1/chat", json={"question": "What is the FD rate?", "session_id": "s" * 32})
    asked = (await client.get("/v1/admin/pulse")).json()
    assert asked["questions"] != first["questions"] and asked["site"] == first["site"]
    r = await client.post("/v1/admin/features", json={"name": "voice", "value": False, "note": "test"}, headers={"x-saarthi-admin": "1"})
    assert r.status_code == 200
    changed = (await client.get("/v1/admin/pulse")).json()
    assert changed["site"] != asked["site"] and changed["questions"] == asked["questions"]
