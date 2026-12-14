"""PDF documents: selection policy, reading (tables, duplicate glyphs, off-page text), page links, device choice."""

from __future__ import annotations

from saarthi.domain import source_kind
from saarthi.ingest.pdf import PdfPolicy, _family, extract_pdf, language_of, select_pdfs, text_quality
from saarthi.rag.engine import highlight_url

HOST = "www.au.bank.in"
B = f"https://{HOST}"


def _pdf(content: str) -> bytes:
    """Minimal one-page PDF (A4, Helvetica) with the given content stream."""
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _text(x: float, y: float, s: str, size: int = 10) -> str:
    return f"BT /F1 {size} Tf {x} {y} Td ({s}) Tj ET\n"


def _table_pdf() -> bytes:
    ops = _text(50, 800, "SCHEDULE OF CHARGES", 16)
    ops += _text(50, 770, "These charges apply to all savings accounts opened at any branch of the bank from April.")
    # 3x3 ruled table: header + 2 rows, columns at x=50,250,400,550; rows at y=700,670,640,610
    for y in (700, 670, 640, 610):
        ops += f"50 {y} m 550 {y} l S\n"
    for x in (50, 250, 400, 550):
        ops += f"{x} 610 m {x} 700 l S\n"
    ops += _text(55, 680, "Service") + _text(255, 680, "Value Account") + _text(405, 680, "Royale Account")
    ops += _text(55, 650, "Debit card annual fee") + _text(255, 650, "INR 349") + _text(405, 650, "INR 499")
    ops += _text(55, 620, "Cheque book") + _text(255, 620, "Free") + _text(405, 620, "Free")
    # fake bold: the same word drawn twice at the same spot
    ops += _text(50, 560, "Important") + _text(50.2, 560, "Important")
    # text off the page (print spread): must be ignored
    ops += _text(700, 500, "Hidden facing page text that nobody can see")
    return _pdf(ops)


def test_extract_pdf_tables_headings_and_cleanup() -> None:
    ex, st = extract_pdf(_table_pdf(), f"{B}/pdf/soc.pdf")
    assert st.pages == 1 and st.tables == 1 and not st.bad_pages
    rows = [b.text for b in ex.blocks if b.kind == "table"]
    assert "Debit card annual fee | Value Account: INR 349 | Royale Account: INR 499" in rows
    assert any(b.kind == "heading" and b.text == "Schedule Of Charges" for b in ex.blocks)
    text = " ".join(b.text for b in ex.blocks)
    assert "Important" in text and "ImportantImportant" not in text and "Important Important" not in text
    assert "Hidden facing page" not in text
    assert all(b.page == 1 for b in ex.blocks)
    assert ex.title  # from the first heading or the file name


def test_text_quality_flags_broken_text_layer() -> None:
    assert not text_quality("��� rupees " * 20).ok
    assert not text_quality("(cid:12)(cid:13)(cid:14)(cid:15) fee " * 5).ok
    assert not text_quality("", has_images=True).ok  # scanned page
    good = "The annual fee for the debit card is INR 349 plus applicable taxes for the savings account variant."
    assert text_quality(good * 3, vocab={"annual", "debit", "card", "plus", "applicable", "taxes", "savings", "account", "variant"}).ok


def test_select_pdfs_policy() -> None:
    links = {
        f"{B}/pdf/credit-card/Schedule-of-Charges-CC.pdf": {f"{B}/credit-cards"},
        f"{B}/pdf/credit-card/old/Schedule-of-Charges-CC.pdf": {f"{B}/credit-cards"},
        f"{B}/stock-exchange-disclosure/2025/outcome.pdf": {f"{B}/investors"},
        f"{B}/pdfs/soc/Consolidated-SOC-Hindi.pdf": {f"{B}/service-fee"},
        f"{B}/pdfs/soc/Consolidated-SOC-English.pdf": {f"{B}/service-fee"},
        f"{B}/pdf/home-loan/SOC_Home_Loan_20_02_2019.pdf": {f"{B}/home-loan"},
        f"{B}/pdf/home-loan/SOC_Home_Loan_01_04_2024.pdf": {f"{B}/home-loan"},
        "https://uidai.gov.in/doc.pdf": {f"{B}/aadhaar-services"},
    }
    chosen, skipped = select_pdfs(links, host=HOST, policy=PdfPolicy(exclude_patterns=["stock-exchange-disclosure"]))
    urls = {c.url for c in chosen}
    assert f"{B}/pdf/credit-card/Schedule-of-Charges-CC.pdf" in urls
    assert f"{B}/pdfs/soc/Consolidated-SOC-English.pdf" in urls
    assert f"{B}/pdf/home-loan/SOC_Home_Loan_01_04_2024.pdf" in urls
    assert len(urls) == 3
    assert skipped["superseded_old_folder"] == 1 and skipped["excluded_by_rule"] == 1 and skipped["translation_hindi"] == 1
    assert skipped["older_version"] == 1 and skipped["other_domain"] == 1
    assert language_of(f"{B}/notice-board-language/x/Marathi.pdf") == "marathi"
    assert _family(f"{B}/a/SOC_Home_Loan_20_02_2019.pdf") == _family(f"{B}/a/old/SOC_Home_Loan_01_04_2024.pdf")


def test_pdf_citation_links_open_the_page() -> None:
    assert highlight_url(f"{B}/pdf/soc.pdf", "INR 349", "c1:3", page=2) == f"{B}/pdf/soc.pdf#page=2"
    assert highlight_url(f"{B}/pdf/soc.pdf", "INR 349", "c1:3") == f"{B}/pdf/soc.pdf"
    assert "#saarthi=" in highlight_url(f"{B}/savings-account", "Annual fee", "c2:1")
    assert source_kind(f"{B}/pdf/soc.pdf") == "pdf"
    assert source_kind(f"{B}/blogs/fd-vs-rd") == "blog"
    assert source_kind(f"{B}/savings-account") == "page"


def test_embedding_device_selection() -> None:
    from saarthi.providers.embeddings import onnx_providers

    providers, device = onnx_providers("cpu")
    assert device == "cpu" and providers == ["CPUExecutionProvider"]
    providers, device = onnx_providers("auto")  # GPU when the CUDA runtime is installed, else CPU
    assert device in ("cuda", "cpu") and providers[-1] == "CPUExecutionProvider"


def test_local_mirror_hybrid_matches_terms_and_filters(tmp_path):
    import asyncio

    from saarthi.domain import Chunk
    from saarthi.providers.embeddings import SparseVec
    from saarthi.storage.vectors import VectorStore

    async def go():
        vs = VectorStore(None, str(tmp_path / "q"))
        await vs.ensure_collection("saarthi_v1", 3)
        vs.use("saarthi_v1")
        mk = lambda i, t, ptype: Chunk(id=f"c{i}", page_id=f"p{i}", url=f"https://x/{i}", title=t, section="", text=t, sentences=[], page_type=ptype)  # noqa: E731
        chunks = [mk(1, "locker rent", "product"), mk(2, "locker tips", "blog"), mk(3, "fd rate", "rates")]
        dense = [[1, 0, 0], [0.9, 0.1, 0], [0, 0, 1]]
        sparse = [SparseVec(indices=[1, 2], values=[1, 1]), SparseVec(indices=[1, 3], values=[1, 1]), SparseVec(indices=[4], values=[1])]
        await vs.upsert(chunks, dense, sparse)
        res = await vs.hybrid([1, 0, 0], SparseVec(indices=[1, 2], values=[1, 1]), 2)
        assert next(c.id for c, _, _ in res) == "c1"
        res = await vs.hybrid([1, 0, 0], SparseVec(indices=[1], values=[1]), 3, exclude_types=["blog"])
        assert "c2" not in [c.id for c, _, _ in res]
        await vs.close()

    asyncio.run(go())


def test_title_version_groups_reissued_documents():
    from saarthi.ingest.pdf import _title, title_version

    a = title_version("Letter MITC_V-2.23_1st Dec26")
    b = title_version("Letter MITC_V-2.19_ 16 May26")
    assert a and b and a[0] == b[0] and a[1] > b[1]
    assert title_version("Letter MITC_V-2.18_ MagniFi 3rd Dec25")[0] != a[0]  # a different product's MITC
    assert title_version("Terms and Conditions") is None
    assert _title({}, [], "https://x/soc-locker-fees-soc-locker-fees.pdf") == "Soc Locker Fees"
