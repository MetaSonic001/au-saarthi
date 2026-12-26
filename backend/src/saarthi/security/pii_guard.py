"""4-Tier CPU-Optimized PII Protection & Optional Request-Scoped Tokenization.

Tier 0: Browser firewall (`widget/src/firewall.ts`) — catches secrets before leaving the device.
Tier 1: Deterministic regex + checksums (`security/pii.py` + GSTIN mod-36, TAN, Voter ID, Passport,
        Driving Licence, Vehicle Reg, IPv4, context-gated Pincode & DOB). IFSC is intentionally NOT
        masked because it is a public branch routing code. Bare ages, rupee amounts, and 1800/1860
        toll-free numbers stay unmasked.
Tier 2: Ultra-cheap contextual gate (< 0.1 ms) — triggers Tier 3 only when contextual PII
        (Indian person names, street addresses, Hinglish/Indic spans) is plausible.
Tier 3: Clean `NERDetector` Protocol (`NoopNERDetector` default + lazy `OnnxNERDetector` for
        INT8 ONNX Chitragupta, `ORT_SEQUENTIAL`, `intra_op_num_threads=2`, `asyncio.Semaphore(2)`).

Policy:
- All secrets, financial IDs, gov IDs, phone, email, DOB, address, IP, pincode -> IRREVERSIBLE masking.
- Person names -> IRREVERSIBLE (`[NAME hidden]`) by default; optional request-scoped `[PERSON_N]`
  reversible mapping only when `allow_reversible_person=True` (never persisted to cache/DB/logs).
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from saarthi.security import pii as base_pii

_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

IRREVERSIBLE_CATEGORIES = frozenset(
    {
        "otp",
        "pin",
        "upi_pin",
        "cvv",
        "password",
        "aadhaar",
        "pan",
        "tan",
        "gstin",
        "card_number",
        "account_number",
        "upi_id",
        "phone",
        "email",
        "passport",
        "driving_licence",
        "voter_id",
        "vehicle_reg",
        "dob",
        "address",
        "ip_address",
        "pincode",
        "name",
    }
)


def gstin_valid(code: str) -> bool:
    """Official GSTIN mod-36 check-digit validator."""
    c = code.upper().strip()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", c):
        return False
    total = 0
    for i, ch in enumerate(c[:14]):
        val = _GSTIN_CHARS.index(ch)
        factor = 1 if i % 2 == 0 else 2
        prod = val * factor
        total += prod // 36 + prod % 36
    check = (36 - (total % 36)) % 36
    return c[14] == _GSTIN_CHARS[check]


# Order matters: GSTIN runs BEFORE PAN (chars 3-12 of a GSTIN are a PAN).
# IFSC is intentionally excluded (public branch routing code, not PII).
_PRE_BASE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gstin", re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", re.I)),
)
_EXTENDED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tan", re.compile(r"\b([A-Z]{4}\d{5}[A-Z])\b", re.I)),
    ("voter_id", re.compile(r"\b([A-Z]{3}\d{7})\b", re.I)),
    ("passport", re.compile(r"(?i)\b(?:passport(?:\s+(?:no|number|num|#))?[\s:=#\-]*)([A-Z][0-9]{7})\b")),
    ("driving_licence", re.compile(r"\b([A-Z]{2}[- ]?\d{2}[- ]?(?:19|20)\d{2}[- ]?\d{7})\b", re.I)),
    ("vehicle_reg", re.compile(r"\b([A-Z]{2}[- ]?\d{1,2}[- ]?[A-Z]{1,3}[- ]?\d{4})\b")),
    ("ip_address", re.compile(r"\b((?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d))\b")),
    # Context-gated: never collide with banking amounts (100000, 500000) or FD/effective dates.
    ("pincode", re.compile(r"(?i)(?:pin\s*-?\s*code|pincode|postal\s+code|zip\s+code|पिन\s*कोड)[\s:=#\-]*([1-9]\d{5})\b")),
    ("dob", re.compile(r"(?i)(?:dob|date\s+of\s+birth|born\s+on|birth\s+date|जन्म\s*(?:तिथि|तारीख))[\s:=#\-]*(\d{1,2}[/\-.]\d{1,2}[/\-.](?:19|20)\d{2})\b")),
)

_CTX_CUES = re.compile(
    r"(?i)(?:\b(?:my\s+name\s+is|i\s+am|i'm|call\s+me|this\s+is|mera\s+naam|meri\s+beti|mere\s+pita|"
    r"main\s+[a-z]+\s+hoon|rehta\s+hoon|rehti\s+hoon|lives?\s+at|residing\s+at|address\s+is|"
    r"house\s+no|flat\s+no|plot\s+no|sector\s+\d+|nagar|marg|colony|road|village|tehsil|district|"
    r"s/o|d/o|w/o|c/o|mr\.|mrs\.|ms\.|shri|smt)\b|मेरा\s+नाम|मेरी\s+बेटी|मैं\s+\S+\s+हूँ|रहता\s+हूँ|रहती\s+हूँ|पता\s*:?|मकान\s+नंबर|नगर|कॉलोनी)"
)
_KNOWN_BANK_PROPER = frozenset(
    {
        "au", "bank", "small", "finance", "fd", "rd", "emi", "upi", "neft", "rtgs", "imps", "kyc", "pan",
        "otp", "pin", "cvv", "ifsc", "nri", "nre", "nro", "fcnr", "rfc", "tds", "tcs", "gst", "sip", "nps",
        "royale", "eternity", "ivy", "platinum", "digital", "salary", "savings", "current", "zenith",
        "vetta", "altura", "plus", "nomo", "lit", "ixigo", "instapay", "paytm", "cheq", "zaggle", "saarthi",
        "india", "indian", "jaipur", "mumbai", "delhi", "pune", "bengaluru", "bangalore", "hyderabad",
        "chennai", "kolkata", "germany", "usa", "dubai", "mba", "what", "which", "when", "where", "how",
        "compare", "personal", "home", "gold", "loan", "credit", "debit", "card", "fixed", "deposit",
    }
)
_TWO_CAPS = re.compile(r"\b([A-Z][a-z]{2,})\s+([A-Z][a-z]{2,})\b")
_UNMAPPED_TOKEN = re.compile(r"\[(?:PERSON|NAME|ADDRESS)_\d+\]")


@dataclass(frozen=True)
class EntitySpan:
    start: int
    end: int
    label: str
    text: str


class NERDetector(Protocol):
    async def detect(self, text: str, *, timeout_s: float = 0.15) -> list[EntitySpan]: ...


class NoopNERDetector:
    async def detect(self, text: str, *, timeout_s: float = 0.15) -> list[EntitySpan]:
        return []


class OnnxNERDetector:
    """Lazy INT8 ONNX Runtime detector for Chitragupta (`ORT_SEQUENTIAL`, pinned threads, Semaphore-bounded)."""

    def __init__(self, model_dir: str | None = None, *, intra_op_threads: int = 2, max_seq_len: int = 192, max_concurrency: int = 2) -> None:
        self.model_dir = model_dir
        self.intra_op_threads = intra_op_threads
        self.max_seq_len = max_seq_len
        self._sem = asyncio.Semaphore(max_concurrency)
        self._session: Any = None
        self._tokenizer: Any = None
        self._id2label: dict[int, str] = {}

    def load(self) -> bool:
        if not self.model_dir or not os.path.isdir(self.model_dir):
            return False
        os.environ.setdefault("OMP_NUM_THREADS", str(self.intra_op_threads))
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
        os.environ.setdefault("MKL_NUM_THREADS", "1")
        try:
            import onnxruntime as ort  # type: ignore[import-untyped]
            from transformers import AutoConfig, AutoTokenizer  # type: ignore[import-untyped]

            onnx_file = os.path.join(self.model_dir, "model_int8.onnx")
            if not os.path.isfile(onnx_file):
                onnx_file = os.path.join(self.model_dir, "model.onnx")
            if not os.path.isfile(onnx_file):
                return False
            opts = ort.SessionOptions()
            opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            opts.intra_op_num_threads = self.intra_op_threads
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self._session = ort.InferenceSession(onnx_file, sess_options=opts, providers=["CPUExecutionProvider"])
            self._tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
            cfg = AutoConfig.from_pretrained(self.model_dir)
            self._id2label = {int(k): str(v) for k, v in (cfg.id2label or {}).items()}
            return True
        except Exception:
            self._session = None
            return False

    @property
    def ready(self) -> bool:
        return self._session is not None and self._tokenizer is not None

    def _infer(self, text: str) -> list[EntitySpan]:
        import numpy as np

        enc = self._tokenizer(text, truncation=True, max_length=self.max_seq_len, return_offsets_mapping=True, return_tensors="np")
        offsets = enc.pop("offset_mapping")[0]
        inputs = {k: v for k, v in enc.items() if k in {i.name for i in self._session.get_inputs()}}
        preds = np.argmax(self._session.run(None, inputs)[0][0], axis=-1)
        spans: list[EntitySpan] = []
        cur_label, cur_start, cur_end = None, -1, -1
        for pid, (s, e) in zip(preds, offsets, strict=True):
            if s == e:
                continue
            tag = self._id2label.get(int(pid), "O")
            if tag == "O":
                if cur_label is not None:
                    spans.append(EntitySpan(cur_start, cur_end, cur_label, text[cur_start:cur_end]))
                    cur_label = None
                continue
            prefix, _, ent = tag.partition("-")
            name = (ent or prefix).lower()
            if prefix == "B" or cur_label != name:
                if cur_label is not None:
                    spans.append(EntitySpan(cur_start, cur_end, cur_label, text[cur_start:cur_end]))
                cur_label, cur_start, cur_end = name, int(s), int(e)
            else:
                cur_end = int(e)
        if cur_label is not None:
            spans.append(EntitySpan(cur_start, cur_end, cur_label, text[cur_start:cur_end]))
        return spans

    async def detect(self, text: str, *, timeout_s: float = 0.15) -> list[EntitySpan]:
        if not self.ready:
            return []
        async with self._sem:
            return await asyncio.wait_for(asyncio.to_thread(self._infer, text), timeout=timeout_s)


@dataclass
class SanitizedResult:
    text: str
    search_text: str
    found: list[str] = field(default_factory=list)
    used_ml: bool = False
    ml_degraded: bool = False
    elapsed_ms: float = 0.0
    _rev_map: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def has_credentials(self) -> bool:
        return any(f in base_pii.CREDENTIAL_TYPES for f in self.found)

    def restore(self, response_text: str) -> str:
        out = response_text
        for placeholder, original in self._rev_map.items():
            out = out.replace(placeholder, original)
        return _UNMAPPED_TOKEN.sub("", out)

    def clear(self) -> None:
        self._rev_map.clear()


def needs_ml_scan(text: str) -> bool:
    """Tier-2 fast contextual gate (< 0.1 ms)."""
    if not text or len(text) < 4:
        return False
    if _CTX_CUES.search(text):
        return True
    for m in _TWO_CAPS.finditer(text):
        if m.group(1).lower() not in _KNOWN_BANK_PROPER and m.group(2).lower() not in _KNOWN_BANK_PROPER:
            return True
    return False


def _apply_patterns(text: str, patterns: tuple[tuple[str, re.Pattern[str]], ...], found: list[str]) -> str:
    out = text
    for kind, pat in patterns:

        def _sub(m: re.Match[str], kind: str = kind) -> str:
            val = m.group(1)
            if "hidden]" in m.group(0):
                return m.group(0)
            if kind == "gstin" and not gstin_valid(val):
                return m.group(0)
            found.append(kind)
            whole = m.group(0)
            s0, s1 = m.start(1) - m.start(0), m.end(1) - m.start(0)
            return f"{whole[:s0]}[{kind.replace('_', ' ').upper()} hidden]{whole[s1:]}"

        out = pat.sub(_sub, out)
    return out


def _apply_entity_spans(
    text: str,
    spans: list[EntitySpan],
    found: list[str],
    *,
    allow_reversible_person: bool,
) -> tuple[str, dict[str, str]]:
    if not spans:
        return text, {}
    ordered = sorted(spans, key=lambda s: (s.start, -(s.end - s.start)))
    non_overlap: list[EntitySpan] = []
    last_end = -1
    for sp in ordered:
        if sp.start < last_end or sp.start < 0 or sp.end > len(text) or sp.start >= sp.end:
            continue
        snippet = text[sp.start : sp.end]
        if "hidden]" in snippet or "[PERSON_" in snippet:
            continue
        non_overlap.append(sp)
        last_end = sp.end
    rev_map: dict[str, str] = {}
    person_idx = 0
    out = text
    for sp in reversed(non_overlap):
        label = sp.label.lower().strip()
        if label in ("person", "per", "name"):
            if allow_reversible_person:
                person_idx += 1
                placeholder = f"[PERSON_{person_idx}]"
                rev_map[placeholder] = text[sp.start : sp.end]
                found.append("person")
                out = f"{out[: sp.start]}{placeholder}{out[sp.end :]}"
            else:
                found.append("name")
                out = f"{out[: sp.start]}[NAME hidden]{out[sp.end :]}"
        else:
            norm_label = label if label in IRREVERSIBLE_CATEGORIES else "pii"
            found.append(norm_label)
            out = f"{out[: sp.start]}[{norm_label.replace('_', ' ').upper()} hidden]{out[sp.end :]}"
    return out, rev_map


def _strip_placeholders_for_search(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\[[A-Z0-9_ ]+(?:hidden|\d+)\]", " ", text)).strip()


async def sanitize(
    text: str,
    *,
    ner: NERDetector | None = None,
    allow_reversible_person: bool = False,
    ml_timeout_s: float = 0.15,
    always_ml: bool = False,
) -> SanitizedResult:
    """Run Tier 1 deterministic (GSTIN-before-PAN + Devanagari digits) -> Tier 2 gate -> optional Tier 3 NER."""
    t0 = time.perf_counter()
    found: list[str] = []
    # Normalize Devanagari digits early so GSTIN/base/extended patterns all see ASCII digits.
    normalized = text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    pre = _apply_patterns(normalized, _PRE_BASE_PATTERNS, found)
    base = base_pii.mask(pre)
    found.extend(base.found)
    masked = _apply_patterns(base.text, _EXTENDED_PATTERNS, found)
    rev_map: dict[str, str] = {}
    used_ml = False
    ml_degraded = False
    if ner is not None and (always_ml or needs_ml_scan(masked)):
        used_ml = True
        try:
            spans = await ner.detect(masked, timeout_s=ml_timeout_s)
            masked, rev_map = _apply_entity_spans(masked, spans, found, allow_reversible_person=allow_reversible_person)
        except Exception:
            ml_degraded = True
    return SanitizedResult(
        text=masked,
        search_text=_strip_placeholders_for_search(masked),
        found=sorted(set(found)),
        used_ml=used_ml,
        ml_degraded=ml_degraded,
        elapsed_ms=round((time.perf_counter() - t0) * 1000, 3),
        _rev_map=rev_map,
    )
