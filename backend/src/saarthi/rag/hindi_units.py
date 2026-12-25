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


_MONTHS = {
    "january": "जनवरी",
    "february": "फ़रवरी",
    "march": "मार्च",
    "april": "अप्रैल",
    "may": "मई",
    "june": "जून",
    "july": "जुलाई",
    "august": "अगस्त",
    "september": "सितंबर",
    "october": "अक्टूबर",
    "november": "नवंबर",
    "december": "दिसंबर",
    "jan": "जनवरी",
    "feb": "फ़रवरी",
    "mar": "मार्च",
    "apr": "अप्रैल",
    "jun": "जून",
    "jul": "जुलाई",
    "aug": "अगस्त",
    "sep": "सितंबर",
    "sept": "सितंबर",
    "oct": "अक्टूबर",
    "nov": "नवंबर",
    "dec": "दिसंबर",
}
_DATE_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")\.?,?\s+(\d{4})\b", re.I)
_DATE_MDY_RE = re.compile(r"\b(" + "|".join(_MONTHS) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)
_DATE_SHORT_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")\.?\s*[’'`]\s*(\d{2})\b", re.I)


def hindi_units(text: str) -> str:
    text = _DATE_RE.sub(lambda m: f"{m[1]} {_MONTHS[m[2].lower()]} {m[3]}", text)
    text = _DATE_MDY_RE.sub(lambda m: f"{m[2]} {_MONTHS[m[1].lower()]} {m[3]}", text)
    text = _DATE_SHORT_RE.sub(lambda m: f"{m[1]} {_MONTHS[m[2].lower()]} 20{m[3]}", text)
    text = re.sub(r"\bcrores?\b", "करोड़", text, flags=re.I)
    return re.sub(r"\bp\.a\.", "सालाना", _TENURE.sub(_hindi, text))
