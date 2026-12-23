"""AU's tables name tenures in English; inside a Hindi sentence they are written in Hindi. Figures never change."""

from __future__ import annotations

import re

_UNIT = {"day": "दिन", "month": "महीने", "year": "साल"}
_ONE = r"\d+(?:\.\d+)?\s*(?:days?|months?|years?)"
_TENURE = re.compile(rf"\b{_ONE}(?:\s+{_ONE})*(?:\s*(?:to|-|–)\s*{_ONE}(?:\s+{_ONE})*)?", re.I)


def _hindi(m: re.Match[str]) -> str:
    t = re.sub(r"\s*(?:\bto\b|–|-)\s*", " से ", m.group(0), flags=re.I)
    return re.sub(r"(\d)\s*(day|month|year)s?\b", lambda u: f"{u[1]} {_UNIT[u[2].lower()]}", t, flags=re.I)


# Stiff labels and one bookish word the model still writes now and then; no figure is touched
_LABELS = {
    "**मान्यता:**": "**यह मानकर:**",
    "**धारणा:**": "**यह मानकर:**",
    "वेतनभोगी": "नौकरीपेशा",
    "**कुल भुगतान:**": "**कुल चुकाना होगा:**",
    "**Kul bhugtan:**": "**Kul dena hoga:**",
    "**Assumption:**": "**Yeh maan kar:**",
}


def plain_labels(text: str) -> str:
    for a, b in _LABELS.items():
        text = text.replace(a, b)
    return text


def hindi_units(text: str) -> str:
    return re.sub(r"\bp\.a\.", "सालाना", _TENURE.sub(_hindi, text))
