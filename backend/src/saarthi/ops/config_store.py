"""Versioned runtime configuration with publish, rollback and an audit trail.

The active version is cached in memory and refreshed every few seconds, so a kill-switch flip from the
admin console reaches every API task within seconds without a redeploy.
"""

from __future__ import annotations

import copy
import time
from typing import Any

import yaml
from sqlalchemy import select, update

from saarthi.config import DATA_DIR
from saarthi.storage.db import ConfigVersion, Database


def default_config() -> dict[str, Any]:
    return yaml.safe_load((DATA_DIR / "runtime_config.yaml").read_text(encoding="utf-8"))


def validate_config(cfg: dict[str, Any], trusted: Any) -> list[str]:
    """Reject configs that would put an unapproved link or a malformed rule live."""
    errors: list[str] = []
    for key in ("features", "channels", "actions", "secure_intents"):
        if key not in cfg:
            errors.append(f"missing section: {key}")
    ids = set()
    for a in cfg.get("actions", []) + cfg.get("channels", []):
        if a.get("id") in ids:
            errors.append(f"duplicate id: {a.get('id')}")
        ids.add(a.get("id"))
        url = a.get("url", "")
        if not url.startswith("https://"):
            errors.append(f"{a.get('id')}: link must be https")
        elif not trusted(url) and "cybercrime.gov.in" not in url:
            errors.append(f"{a.get('id')}: link is not on an approved AU domain")
    channel_ids = {c["id"] for c in cfg.get("channels", [])}
    for s in cfg.get("secure_intents", []):
        for c in s.get("channels", []):
            if c not in channel_ids:
                errors.append(f"secure intent {s.get('id')}: unknown channel {c}")
    return errors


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
