"""Hides personal details. One module for every place that reads or stores what a customer wrote.

    from saarthi import privacy
    privacy.mask("my OTP is 123456").text            # rules and checksums only: always on, nothing to load
    privacy.mask(text, model=rt.pii).text             # the same, then the model for names and addresses

Two layers. The rules (rules.py) are exact: keywords, shapes and check digits (Aadhaar, cards), mirrored in the browser
(widget/src/firewall.ts). The model (model.py) finds what has no fixed shape, such as a name or a postal address, in 12
Indian languages. The console switch "PII model" turns only the model off; the rules cannot be turned off.
"""

from saarthi.privacy.model import PiiModel
from saarthi.privacy.rules import CREDENTIAL_TYPES, HIDDEN, MaskResult, credential_notice, luhn_valid, mentions_secret, only_secret, verhoeff_valid
from saarthi.privacy.rules import mask as _rules

__all__ = [
    "CREDENTIAL_TYPES",
    "HIDDEN",
    "MaskResult",
    "PiiModel",
    "credential_notice",
    "luhn_valid",
    "mask",
    "mentions_secret",
    "only_secret",
    "verhoeff_valid",
]


def mask(text: str, before: str = "", *, model: PiiModel | None = None) -> MaskResult:
    """Hide secrets and personal details. `before` is the customer's previous message ("my OTP is" … "123456")."""
    out = _rules(text, before)
    if model is None or not out.text.strip():
        return out
    masked, found = model.mask(out.text)
    return MaskResult(text=masked, found=sorted({*out.found, *found}))
