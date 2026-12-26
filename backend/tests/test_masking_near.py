"""Secrets with any words between the keyword and the value. The same cases run against the browser (widget/test/firewall.test.ts)."""

import json
from pathlib import Path

import pytest

from saarthi import privacy as pii

CASES = json.loads((Path(__file__).parent / "data" / "masking_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("text", "secret"), CASES["hide"])
def test_secret_near_its_keyword_is_hidden(text: str, secret: str) -> None:
    r = pii.mask(text)
    assert secret not in r.text
    assert "hidden]" in r.text
    assert pii.mask(r.text).text == r.text


@pytest.mark.parametrize("text", CASES["keep"])
def test_other_numbers_are_kept(text: str) -> None:
    r = pii.mask(text)
    assert r.text == text
    assert not r.has_credentials


@pytest.mark.parametrize(("before", "text"), CASES["then"])
def test_a_bare_number_after_talk_of_a_secret_is_hidden(before: str, text: str) -> None:
    r = pii.mask(text, before)
    assert r.text == "[OTP hidden]"
    assert r.has_credentials


@pytest.mark.parametrize(("before", "text"), CASES["then_keep"])
def test_a_bare_number_after_anything_else_is_kept(before: str, text: str) -> None:
    assert pii.mask(text, before).text == text


@pytest.mark.parametrize(
    ("text", "nothing_asked"),
    [
        ("write my otp is here: [OTP hidden]", True),
        ("mera otp ye raha [OTP hidden]", True),
        ("मेरा ओटीपी यहाँ है: [OTP hidden]", True),
        ("[CARD NUMBER hidden]", True),
        ("take my otp [OTP hidden] and see my balance", False),
        ("otp [OTP hidden] FD rate?", False),
        ("my otp is here", False),
    ],
)
def test_a_message_that_is_only_a_secret_is_told_apart(text: str, nothing_asked: bool) -> None:
    assert pii.only_secret(text) is nothing_asked
