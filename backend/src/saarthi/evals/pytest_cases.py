"""Pytest plugin for the Tests page: one JSON line per finished test, with what the test says about itself.

Used as `pytest -p saarthi.evals.pytest_cases --cases-out FILE`; it changes nothing about how the tests run.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any

from saarthi.evals.explain import note

_MAX_LINES = 60
_out: Path | None = None
_about: dict[str, dict[str, Any]] = {}


def pytest_addoption(parser: Any) -> None:
    parser.addoption("--cases-out", default=None, help="file to append one JSON line per finished test to")


def pytest_configure(config: Any) -> None:
    global _out
    _out = Path(p).resolve() if (p := config.getoption("--cases-out")) else None  # a test may change the working folder


def say(name: str) -> str:
    """ "test_wrong_page_is_reported" → "Wrong page is reported": what a test without a docstring checks."""
    words = re.sub(r"^test_?", "", name).replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def pytest_collection_modifyitems(items: list[Any]) -> None:
    for item in items:
        fn = getattr(item, "function", None)
        try:
            code = "".join(inspect.getsource(fn).splitlines(keepends=True)[:_MAX_LINES]) if fn else ""
        except (OSError, TypeError):
            code = ""
        _about[item.nodeid] = {
            "file": item.location[0].replace("\\", "/"),
            "line": (item.location[1] or 0) + 1,
            "file_about": inspect.cleandoc(getattr(item.module, "__doc__", "") or ""),
            "test": item.originalname or item.name,
            "with": item.callspec.id if hasattr(item, "callspec") else "",
            "about": " ".join(inspect.cleandoc(getattr(fn, "__doc__", "") or "").split()) or note(item.nodeid) or say(item.originalname or item.name),
            "code": code,
        }


def pytest_runtest_logreport(report: Any) -> None:
    if _out is None or not (report.when == "call" or (report.when == "setup" and not report.passed)):
        return
    known = hasattr(report, "wasxfail")
    result = "known" if known or report.skipped else "right" if report.passed else "wrong"
    crash = getattr(getattr(report.longrepr, "reprcrash", None), "message", "") if report.failed else str(getattr(report, "wasxfail", ""))
    row = {"id": report.nodeid, **_about.get(report.nodeid, {}), "result": result, "why": crash[:600], "seconds": round(report.duration, 3)}
    with _out.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
