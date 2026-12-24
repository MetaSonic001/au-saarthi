"""Secrets with any words between the keyword and the value. The same cases run against the browser (widget/test/firewall.test.ts)."""

import json
from pathlib import Path

import pytest

from saarthi.security import pii

CASES = json.loads((Path(__file__).parent / "data" / "masking_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("text", "secret"), CASES["hide"])
def test_secret_near_its_keyword_is_hidden(text: str, secret: str) -> None:
    r = pii.mask(text)
    assert secret not in r.text
    assert r.has_credentials
    assert pii.mask(r.text).text == r.text


@pytest.mark.parametrize("text", CASES["keep"])
def test_other_numbers_are_kept(text: str) -> None:
    r = pii.mask(text)
    assert r.text == text
    assert not r.has_credentials
