"""Regenerate src/saarthi/data/config_default_hashes.json: the fingerprint of every value each runtime-config section
has had in a released runtime_config.yaml, and after each later release upgrade added to it. On start-up a section
that still matches one of these (no admin edited it) is refreshed to the current default.

Run from backend/ after changing runtime_config.yaml:  uv run python scripts/config_hashes.py
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml

from saarthi.ops.config_store import fingerprint, upgrade_config

YAML = "backend/src/saarthi/data/runtime_config.yaml"
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "backend/src/saarthi/data/config_default_hashes.json"


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf-8")  # noqa: S603, S607 (fixed git commands)


def main() -> None:
    commits = _git("log", "--reverse", "--format=%H", "--", YAML).split()
    versions = [yaml.safe_load(_git("show", f"{c}:{YAML}")) for c in commits]
    versions.append(yaml.safe_load((ROOT / YAML).read_text(encoding="utf-8")))
    seen: dict[str, set[str]] = {}
    for i, cfg in enumerate(versions):
        for later in [None, *versions[i + 1 :]]:
            if later is not None:
                cfg, _ = upgrade_config(cfg, later)
            for key, val in cfg.items():
                seen.setdefault(key, set()).add(fingerprint(val))
    OUT.write_text(json.dumps({k: sorted(v) for k, v in sorted(seen.items())}, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {sum(len(v) for v in seen.values())} fingerprints from {len(versions)} versions")


if __name__ == "__main__":
    main()
