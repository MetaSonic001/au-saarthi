""" "Where do I find..." questions are told apart from questions about facts, and cross-sell sections are recognised."""


def test_cross_sell_sections_detected() -> None:
    from saarthi.rag.retriever import _CROSS_SELL

    assert _CROSS_SELL.search("AU Value Savings Account › More from the world of AU › AU Royale Savings Account")
    assert _CROSS_SELL.search("More from the world of AU")
    assert not _CROSS_SELL.search("AU Royale Savings Account › Benefits that match your lifestyle")
    assert not _CROSS_SELL.search("")
