""" "Where do I find..." questions are told apart from questions about facts, and cross-sell sections are recognised."""

from saarthi.rag.engine import _NAV


def test_navigation_questions_detected() -> None:
    for q in [
        "Where can I find the latest schedule of charges?",
        "where do i download the FD form",
        "link to the service charges page",
        "schedule of charges kahan milega?",
        "शुल्क की सूची कहाँ मिलेगी?",
    ]:
        assert _NAV.search(q), q


def test_fact_questions_not_navigation() -> None:
    for q in ["What is the senior citizen FD rate?", "Compare AU Royale and Digital savings", "What documents are required?"]:
        assert not _NAV.search(q), q


def test_cross_sell_sections_detected() -> None:
    from saarthi.rag.retriever import _CROSS_SELL

    assert _CROSS_SELL.search("AU Value Savings Account › More from the world of AU › AU Royale Savings Account")
    assert _CROSS_SELL.search("More from the world of AU")
    assert not _CROSS_SELL.search("AU Royale Savings Account › Benefits that match your lifestyle")
    assert not _CROSS_SELL.search("")
