"""Versioned runtime configuration with publish, rollback and an audit trail.

The active version is cached in memory and refreshed every few seconds, so a kill-switch flip from the
admin console reaches every API task within seconds without a redeploy.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit

import yaml
from sqlalchemy import select, update

from saarthi.config import DATA_DIR
from saarthi.storage.db import ConfigVersion, Database


def default_config() -> dict[str, Any]:
    return yaml.safe_load((DATA_DIR / "runtime_config.yaml").read_text(encoding="utf-8"))


# Government help lines a channel button may point to (besides AU's own domains).
OFFICIAL_HELP_HOSTS = {"cybercrime.gov.in", "telemanas.mohfw.gov.in"}


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def shipped_fingerprints() -> dict[str, list[str]]:
    """Fingerprints of every value each section has had in a released runtime_config.yaml (also after a release
    upgrade added to it). Regenerate with `python scripts/config_hashes.py` whenever runtime_config.yaml changes."""
    path = DATA_DIR / "config_default_hashes.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def refresh_untouched(cfg: dict[str, Any], defaults: dict[str, Any], shipped: dict[str, list[str]]) -> tuple[dict[str, Any], list[str]]:
    """Replace a section with the current shipped default when it still holds an older shipped default, i.e. no
    admin has edited it. A section an admin changed never matches a shipped fingerprint, so it is kept as it is."""
    out = copy.deepcopy(cfg)
    refreshed: list[str] = []
    for key, val in defaults.items():
        if key in out and out[key] != val and fingerprint(out[key]) in set(shipped.get(key, ())):
            out[key] = copy.deepcopy(val)
            refreshed.append(key)
    return out, refreshed


def validate_config(cfg: dict[str, Any], trusted: Any) -> list[str]:
    """Reject configs that would put an unapproved link or a malformed rule live."""
    errors: list[str] = []
    for key in ("features", "channels", "actions", "secure_intents"):
        if key not in cfg:
            errors.append(f"missing section: {key}")
    ids = set()
    # AU's own application journeys live on AU subdomains (fixed-deposit.au.bank.in, …): allowed only when listed.
    link_hosts = {h.lower() for h in cfg.get("link_hosts", []) if str(h).lower().endswith((".au.bank.in", ".aubank.in"))}
    for h in cfg.get("link_hosts", []):
        if str(h).lower() not in link_hosts:
            errors.append(f"link host {h}: only AU subdomains can be added")
    for a in cfg.get("actions", []) + cfg.get("channels", []):
        if a.get("id") in ids:
            errors.append(f"duplicate id: {a.get('id')}")
        ids.add(a.get("id"))
        url = a.get("url", "")
        host = (urlsplit(url).hostname or "").lower()
        if not url.startswith("https://"):
            errors.append(f"{a.get('id')}: link must be https")
        elif not trusted(url) and host not in link_hosts and host not in OFFICIAL_HELP_HOSTS:
            errors.append(f"{a.get('id')}: link is not on an approved AU domain")
    action_ids = {a.get("id") for a in cfg.get("actions", [])}
    products = cfg.get("products") or {}
    journey_ids = {j.get("id") for j in cfg.get("journeys", [])}
    for pid, p in products.items():
        for key in ("start", "learn"):
            if p.get(key) and p[key] not in action_ids:
                errors.append(f"product {pid}: unknown {key} button {p[key]}")
        for other in p.get("beats") or []:
            if other not in products:
                errors.append(f"product {pid}: beats unknown product {other}")
        if p.get("journey") and p["journey"] not in journey_ids:
            errors.append(f"product {pid}: unknown journey {p['journey']}")
        for pat in p.get("match", []):
            try:
                re.compile(pat)
            except re.error:
                errors.append(f"product {pid}: bad pattern {pat}")
    tables = cfg.get("rate_tables") or {}
    for j in cfg.get("journeys", []):
        jid = j.get("id")
        if not j.get("steps"):
            errors.append(f"journey {jid}: no steps")
        for o in j.get("outcomes", []):
            for pid in o.get("products", []) + [(o.get("details") or {}).get("product")] + [i.get("product") for i in o.get("items", [])]:
                if pid and pid not in products:
                    errors.append(f"journey {jid}: unknown product {pid}")
            calc = o.get("calculator") or {}
            for t in (calc.get("table"), calc.get("senior_table")):
                if t and t.split("_")[0] not in tables:
                    errors.append(f"journey {jid}: rate table {t} names no product in rate_tables")
            for aid in o.get("extra_actions", []):
                if aid not in action_ids:
                    errors.append(f"journey {jid}: unknown button {aid}")
            for it in o.get("items", []):
                if not trusted(it.get("url", "")):
                    errors.append(f"journey {jid}: item link is not on AU's site")
    channel_ids = {c["id"] for c in cfg.get("channels", [])}
    for s in cfg.get("secure_intents", []):
        for c in s.get("channels", []):
            if c not in channel_ids:
                errors.append(f"secure intent {s.get('id')}: unknown channel {c}")
    return errors


def upgrade_config(cfg: dict[str, Any], defaults: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Add what a newer release introduced (sections, buttons, feature flags) to an existing config, without
    touching anything an admin set: existing keys, labels and links are kept."""
    out = copy.deepcopy(cfg)
    added: list[str] = []
    for key, val in defaults.items():
        if key not in out:
            out[key] = copy.deepcopy(val)
            added.append(key)
    for key in ("features", "nudges"):
        for k, v in (defaults.get(key) or {}).items():
            if k not in out.setdefault(key, {}):
                out[key][k] = v
                added.append(f"{key}.{k}")
    for key in ("actions", "channels"):
        have = {a.get("id") for a in out.get(key, [])}
        for a in defaults.get(key, []):
            if a.get("id") not in have:
                out.setdefault(key, []).append(copy.deepcopy(a))
                added.append(f"{key}:{a.get('id')}")
    by_name = {p.get("name"): p for p in (defaults.get("eligibility") or {}).get("products", [])}
    for p in (out.get("eligibility") or {}).get("products", []):
        for k, v in (by_name.get(p.get("name")) or {}).items():
            if k not in p:
                p[k] = v
                added.append(f"eligibility:{p.get('name')}.{k}")
    return out, added


class ConfigStore:
    def __init__(self, db: Database, refresh_s: float = 3.0) -> None:
        self.db = db
        self.refresh_s = refresh_s
        self._cache: tuple[float, int, dict[str, Any]] | None = None

    async def bootstrap(self) -> None:
        async with self.db.session() as s:
            exists = (await s.execute(select(ConfigVersion.id).limit(1))).first()
            if not exists:
                s.add(ConfigVersion(author="system", note="initial defaults", data=default_config(), active=True))
                return
        _, current = await self.active()
        defaults = default_config()
        merged, refreshed = refresh_untouched(current, defaults, shipped_fingerprints())
        merged, added = upgrade_config(merged, defaults)
        if refreshed or added:
            parts = ([f"refreshed {', '.join(refreshed)}"] if refreshed else []) + (
                ["added " + ", ".join(added[:12]) + (f" (+{len(added) - 12} more)" if len(added) > 12 else "")] if added else []
            )
            await self.publish(merged, "system", "release upgrade: " + "; ".join(parts))

    async def active(self) -> tuple[int, dict[str, Any]]:
        now = time.monotonic()
        if self._cache and now - self._cache[0] < self.refresh_s:
            return self._cache[1], self._cache[2]
        async with self.db.session() as s:
            row = (await s.execute(select(ConfigVersion).where(ConfigVersion.active.is_(True)).order_by(ConfigVersion.id.desc()).limit(1))).scalar_one_or_none()
        if row is None:
            version, data = 0, default_config()
        else:
            version, data = row.id, row.data
        self._cache = (now, version, data)
        return version, data

    def invalidate(self) -> None:
        self._cache = None

    async def publish(self, data: dict[str, Any], author: str, note: str) -> int:
        async with self.db.session() as s:
            await s.execute(update(ConfigVersion).values(active=False))
            row = ConfigVersion(author=author, note=note, data=data, active=True)
            s.add(row)
            await s.flush()
            vid = row.id
        await self.db.audit(author, "config.publish", version=vid, note=note)
        self.invalidate()
        return vid

    async def rollback(self, version_id: int, author: str) -> None:
        async with self.db.session() as s:
            target = await s.get(ConfigVersion, version_id)
            if target is None:
                raise KeyError(version_id)
            await s.execute(update(ConfigVersion).values(active=False))
            target.active = True
        await self.db.audit(author, "config.rollback", version=version_id)
        self.invalidate()

    async def set_feature(self, name: str, value: bool, author: str, note: str = "") -> int:
        _, cur = await self.active()
        data = copy.deepcopy(cur)
        data.setdefault("features", {})[name] = value
        vid = await self.publish(data, author, note or f"feature {name} = {value}")
        await self.db.audit(author, "feature.set", name=name, value=value, version=vid, note=note)
        return vid

    async def history(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self.db.session() as s:
            rows = (await s.execute(select(ConfigVersion).order_by(ConfigVersion.id.desc()).limit(limit))).scalars().all()
        return [{"id": r.id, "created_at": r.created_at, "author": r.author, "note": r.note, "active": r.active} for r in rows]

    async def get(self, version_id: int) -> dict[str, Any] | None:
        async with self.db.session() as s:
            row = await s.get(ConfigVersion, version_id)
            return row.data if row else None
