"""Finds personal details that have no fixed shape (names, addresses, dates of birth) with a small token tagger.

cbx-indic-pii-extractor-36M (Apache-2.0), ONNX, on the CPU: 12 Indian languages and English, typed in any script. The
files are fetched once (`saarthi models`) and checked against the hashes below. Without them the rules work alone.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger(__name__)

SOURCE = "https://huggingface.co/CobuildX-AI/cbx-indic-pii-extractor-36M/resolve/98b3449b18bc1dbf80b891ffbe58dabf1d95475c"
FILES = {  # name here → (path there, sha256)
    "model.onnx": ("onnx/model.onnx", "fc5b66cbd5370a07656707bfa3ddc140472ecbdd016783d7c47bc31573483793"),
    "tokenizer.json": ("tokenizer.json", "7a0c609dee5a3dd0560e2efb57aa6590bc1ad271f4330bf3143c892b2dac5393"),
    "pii_config.json": ("pii_config.json", ""),
}
_CLS, _SEP, _MAX_TOKENS = 1, 1, 2000
_SURE = 0.85  # below this the words stay: hiding a product's name would cost the customer their answer

# The model's label → our name for it. Amounts, dates, ages and web addresses are what questions are about, so they stay.
_TYPES = {
    "PERSON": "name", "ADDRESS": "address", "DATE_OF_BIRTH": "date_of_birth", "PHONE": "phone", "EMAIL": "email", "UPI_ID": "upi_id",
    "BANK_ACCOUNT": "account_number", "CUSTOMER_ID": "account_number", "PAYMENT_CARD": "card_number", "AADHAAR": "aadhaar", "PAN": "pan",
    "VOTER_ID": "id_number", "PASSPORT": "id_number", "DRIVERS_LICENSE": "id_number", "RATION_CARD": "id_number", "NATIONAL_ID": "id_number",
    "TAX_ID": "id_number", "EMPLOYEE_ID": "id_number", "VEHICLE_REG": "id_number",
}  # fmt: skip
_NUMBERS = frozenset(_TYPES.values()) - {"name", "address", "date_of_birth", "email", "upi_id"}
# "FD in Shanti Nagar" asks for a branch; "Lakshmi scheme" and "who is the MD" are not about the customer either.
_PLACE = re.compile(r"\b(nagar|road|marg|colony|vihar|bazaa?r|chowk|sector|puram?|ganj|branch|market|enclave)\b", re.I)
_NOT_THEM = re.compile(r"\b(who is|kaun|md|ceo|chairman|director|founder|scheme|yojana|branch|atm|near|bank)\b|कौन|योजना|शाखा", re.I)
_THEM = re.compile(r"\b(my name|naam|this is|i am|i'm|my (father|mother|wife|husband|son|daughter))\b|नाम", re.I)
# their situation, not where they live
_MONEY = re.compile(r"₹|\brs\b|salar|earn|income|kama|lakh|crore|month|year|loan|\bfd\b|सैलरी|कमा|लाख|महीन|साल", re.I)
_CUSTOMER_KINDS = frozenset({"senior", "citizen", "सीनियर", "सिटीजन", "सिटिजन", "वरिष्ठ", "नागरिक"})
_EDGES = " =.\"'*<>:;,`।"


class PiiModel:
    def __init__(self, folder: Path, *, threads: int = 1, keep: frozenset[str] = frozenset()) -> None:
        """`keep`: words that are never a person here, such as the names of AU's products."""
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads, opts.inter_op_num_threads = threads, 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")  # idle threads must not hold a core
        self._run = ort.InferenceSession(str(folder / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self._tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self._tags: list[str] = json.loads((folder / "pii_config.json").read_text(encoding="utf-8"))["tags"]
        self._keep = keep

    def never_a_person(self, names: list[str]) -> None:
        """AU's product names ("Royale", "Vikaas"), so that a question about one is not read as a person."""
        self._keep |= {w for n in names for w in re.findall(r"[^\s\d.,/-]{4,}", n.lower())} | _CUSTOMER_KINDS

    @classmethod
    def load(cls, folder: Path, **kw: Any) -> PiiModel | None:
        """The model, or None when its files are missing or not the ones we checked."""
        try:
            if not all((folder / f).exists() for f in FILES):
                log.warning("pii.model_missing", folder=str(folder), effect="rules only", fix="saarthi models")
                return None
            for name, (_, want) in FILES.items():
                if want and hashlib.sha256((folder / name).read_bytes()).hexdigest() != want:
                    log.error("pii.model_changed", file=name, effect="rules only")
                    return None
            return cls(folder, **kw)
        except Exception as exc:
            log.error("pii.model_failed", error=repr(exc)[:200], effect="rules only")
            return None

    def find(self, text: str) -> list[tuple[str, int, int]]:
        """(type, start, end) of each personal detail."""
        import numpy as np

        enc = self._tok.encode(text, add_special_tokens=False)
        ids = enc.ids[:_MAX_TOKENS]
        if not ids:
            return []
        logits = self._run.run(None, {"input_ids": np.array([[_CLS, *ids, _SEP]], dtype=np.int64)})[0][0][1:-1]
        p = np.exp(logits - logits.max(-1, keepdims=True))
        p /= p.sum(-1, keepdims=True)
        spans: list[list[Any]] = []  # [label, start, end, lowest certainty]
        open_ = False
        for (a, b), t, sure in zip(enc.offsets, p.argmax(-1), p.max(-1), strict=False):
            if a >= b or not text[a:b].strip():
                continue
            tag = self._tags[int(t)]
            if tag == "O":
                open_ = False
                continue
            start, label = tag[0] == "B", tag[2:]
            if open_ and spans[-1][0] == label and (not start or a == spans[-1][2]):
                spans[-1][2], spans[-1][3] = b, min(spans[-1][3], float(sure))
            else:
                spans.append([label, a, b, float(sure)])
            open_ = True
        out = []
        for label, a, b, sure in spans:
            while a < b and text[a] in _EDGES:
                a += 1
            while b > a and text[b - 1] in _EDGES:
                b -= 1
            kind = _TYPES.get(label)
            if (a and text[a - 1].isalpha() and text[a].isalpha()) or (b < len(text) and text[b].isalpha() and text[b - 1].isalpha()):
                continue  # part of a word ("Vika" of "Vikaas") is no detail
            if kind and sure >= _SURE and self._personal(kind, text[a:b]) and "hidden]" not in text[a : b + 8]:
                if kind == "name" and _NOT_THEM.search(text) and not _THEM.search(text[:a]):
                    continue
                out.append((kind, a, b))
        return out

    def _personal(self, kind: str, value: str) -> bool:
        words = re.findall(r"[^\s\d.,/-]+", value.lower())
        if kind == "name":
            mixed = value[:1].isupper() and any(w[:1].islower() for w in re.findall(r"[A-Za-z]+", value))  # "Someone withdrew"
            return len(value) > 2 and not mixed and not _PLACE.search(value) and not any(w in self._keep for w in words)
        if kind == "address":  # "Jaipur" or a PIN code alone is how people ask for a branch
            return len(value) >= 15 and len(words) >= 2 and bool(re.search(r"\d", value)) and not _MONEY.search(value)
        return kind not in _NUMBERS or len(re.findall(r"\d", value)) >= 6

    def mask(self, text: str) -> tuple[str, list[str]]:
        found = self.find(text)
        for kind, a, b in reversed(found):
            year = re.search(r"(?:19|20)\d\d", text[a:b]) if kind == "date_of_birth" else None
            text = f"{text[:a]}[{kind.replace('_', ' ').upper()} hidden]{f' (born {year.group(0)})' if year else ''}{text[b:]}"
        return text, [k for k, _, _ in found]


def fetch(folder: Path) -> list[str]:
    """Download the model's files (about 148 MB), keeping only ones that match their hash."""
    import httpx

    folder.mkdir(parents=True, exist_ok=True)
    done = []
    for name, (path, want) in FILES.items():
        if (folder / name).exists():
            continue
        body = httpx.get(f"{SOURCE}/{path}", follow_redirects=True, timeout=300).raise_for_status().content
        if want and hashlib.sha256(body).hexdigest() != want:
            raise ValueError(f"{name} is not the file we checked")
        (folder / name).write_bytes(body)
        done.append(name)
    return done
