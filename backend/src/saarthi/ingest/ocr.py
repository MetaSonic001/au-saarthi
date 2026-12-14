"""OCR for PDF pages whose text layer is missing or unreadable (scans, broken fonts, overlapping layers).

AU's PDFs are mostly born-digital, so OCR is a fallback that runs only on pages that fail the text-quality check
(see pdf.py). Backends, chosen with SAARTHI_OCR_BACKEND:

* ``rapidocr`` – PaddleOCR (PP-OCRv5) models on ONNX Runtime, via RapidOCR (Apache-2.0). Runs locally on CPU, or on
  an NVIDIA GPU when the GPU runtime is installed. English and Devanagari (Hindi) recognisers. Default when installed.
* ``vlm`` – a vision-language model behind any OpenAI-compatible endpoint (GPT-class model, Bedrock gateway, a
  self-hosted Qwen-VL / PaddleOCR-VL / Chandra, …). Best for complex tables; costs per page; off unless configured.
* ``textract`` – AWS Textract in ap-south-1 (English/Latin scripts only, ~$1.50 per 1,000 pages). Production option.
* ``none`` – never OCR; pages that need it are reported so the content team can supply a text version.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass
from typing import Protocol

import structlog

from saarthi.config import Settings

log = structlog.get_logger()


@dataclass
class OcrLine:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    score: float = 1.0


class OcrEngine(Protocol):
    name: str

    def page_lines(self, png: bytes, lang: str = "en") -> list[OcrLine]: ...


class RapidOcrEngine:
    """PaddleOCR models through RapidOCR. One engine per script, created lazily (models download on first use)."""

    name = "rapidocr"

    def __init__(self, settings: Settings) -> None:
        from saarthi.providers.embeddings import onnx_providers

        self._cuda = onnx_providers(settings.embed_device)[1] == "cuda"
        self._engines: dict[str, object] = {}

    def _engine(self, lang: str) -> object:
        if lang not in self._engines:
            from rapidocr import RapidOCR
            from rapidocr.utils.typings import LangRec, ModelType, OCRVersion

            params = {
                "Global.log_level": "warning",
                "EngineConfig.onnxruntime.use_cuda": self._cuda,
                # PP-OCRv5: server detector (more accurate on dense tables), language-specific mobile recogniser.
                "Det.ocr_version": OCRVersion.PPOCRV5,
                "Det.model_type": ModelType.SERVER if self._cuda else ModelType.MOBILE,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.MOBILE,
                "Rec.lang_type": LangRec.DEVANAGARI if lang == "hi" else LangRec.EN,
            }
            self._engines[lang] = RapidOCR(params=params)
            log.info("ocr.ready", backend="rapidocr", lang=lang, cuda=self._cuda)
        return self._engines[lang]

    def page_lines(self, png: bytes, lang: str = "en") -> list[OcrLine]:
        import numpy as np
        from PIL import Image

        img = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
        res = self._engine(lang)(img)  # type: ignore[operator]
        out: list[OcrLine] = []
        boxes = getattr(res, "boxes", None)
        if boxes is None:
            return out
        for box, txt, score in zip(boxes, res.txts, res.scores, strict=False):  # type: ignore[attr-defined]
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            out.append(OcrLine(str(txt), float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys)), float(score)))
        return out


class VlmOcrEngine:
    """Transcribe a page image with a vision-language model. Returns one OcrLine per output line, in reading order;
    markdown tables come back as `| a | b |` lines, which pdf.py turns into labelled rows."""

    name = "vlm"
    PROMPT = (
        "Transcribe this page of a bank document exactly. Keep the reading order. Write headings as '# ' lines and "
        "tables as GitHub markdown tables with the header row. Do not summarise, translate or add anything."
    )

    def __init__(self, settings: Settings) -> None:
        import httpx

        key = settings.ocr_vlm_api_key or settings.llm_api_key
        self._model = settings.ocr_vlm_model
        self._url = (settings.ocr_vlm_base_url or settings.llm_base_url).rstrip("/") + "/chat/completions"
        self._client = httpx.Client(timeout=120, headers={"Authorization": f"Bearer {key.get_secret_value() if key else ''}"})

    def page_lines(self, png: bytes, lang: str = "en") -> list[OcrLine]:
        img = "data:image/png;base64," + base64.b64encode(png).decode()
        body = {
            "model": self._model,
            "temperature": 0,
            "messages": [{"role": "user", "content": [{"type": "text", "text": self.PROMPT}, {"type": "image_url", "image_url": {"url": img}}]}],
        }
        r = self._client.post(self._url, json=body)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"] or ""
        return [OcrLine(t, 0, i * 10.0, 0, i * 10.0 + 8) for i, t in enumerate(text.splitlines()) if t.strip()]


class TextractEngine:
    name = "textract"

    def __init__(self, settings: Settings) -> None:
        import boto3

        self._client = boto3.client("textract", region_name=settings.aws_region)

    def page_lines(self, png: bytes, lang: str = "en") -> list[OcrLine]:
        if lang == "hi":
            return []  # Textract does not read Devanagari
        res = self._client.detect_document_text(Document={"Bytes": png})
        out = []
        for b in res.get("Blocks", []):
            if b.get("BlockType") == "LINE":
                bb = b["Geometry"]["BoundingBox"]
                out.append(
                    OcrLine(
                        b["Text"],
                        bb["Left"] * 1000,
                        bb["Top"] * 1000,
                        (bb["Left"] + bb["Width"]) * 1000,
                        (bb["Top"] + bb["Height"]) * 1000,
                        b.get("Confidence", 100) / 100,
                    )
                )
        return out


def build_ocr(settings: Settings) -> OcrEngine | None:
    backend = settings.ocr_backend
    try:
        if backend in ("auto", "rapidocr"):
            import rapidocr  # noqa: F401

            return RapidOcrEngine(settings)
        if backend == "vlm":
            return VlmOcrEngine(settings)
        if backend == "textract":
            return TextractEngine(settings)
    except ImportError:
        if backend != "auto":
            log.warning("ocr.unavailable", backend=backend, hint="uv sync --extra ocr (rapidocr) or --extra aws (textract)")
    return None


_WS = re.compile(r"\s+")


def lines_to_text(lines: list[OcrLine], page_width: float) -> list[str]:
    """Order OCR lines for reading: detect a two-column layout, then sort each column top-to-bottom and merge boxes
    on the same baseline into one line."""
    if not lines:
        return []
    mid = page_width / 2
    left = [ln for ln in lines if ln.x1 <= mid + page_width * 0.02]
    right = [ln for ln in lines if ln.x0 >= mid - page_width * 0.02]
    two_col = len(left) > 5 and len(right) > 5 and (len(left) + len(right)) >= 0.85 * len(lines)
    columns = [left, [ln for ln in lines if ln not in left]] if two_col else [lines]
    out: list[str] = []
    for col in columns:
        col = sorted(col, key=lambda ln: (round(ln.top / 6), ln.x0))
        cur: list[OcrLine] = []
        for ln in col:
            if cur and abs(ln.top - cur[-1].top) > max(6.0, (cur[-1].bottom - cur[-1].top) * 0.6):
                out.append(_WS.sub(" ", " ".join(x.text for x in sorted(cur, key=lambda x: x.x0))).strip())
                cur = []
            cur.append(ln)
        if cur:
            out.append(_WS.sub(" ", " ".join(x.text for x in sorted(cur, key=lambda x: x.x0))).strip())
    return [t for t in out if t]
