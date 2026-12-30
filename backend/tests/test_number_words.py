"""Terms said in words, and a kind of loan AU does not have."""

import pytest

from saarthi.rag.loan_rates import kinds_named
from saarthi.rag.tenure import asked_tenure


@pytest.mark.parametrize(
    ("said", "months"),
    [
        ("एक साल की FD पर सीनियर सिटीजन को कितना ब्याज मिलेगा?", 12.0),
        ("dedh saal ki FD", 18.0),
        ("one year FD", 12.0),
        ("savings at 7% a year", None),
        ("ek mahine mein kitna", None),
    ],
)
def test_term_in_words(said: str, months: float | None) -> None:
    assert asked_tenure(said) == months


def test_kind_of_loan_named() -> None:
    assert kinds_named("What is the interest rate on a boat loan?") == ["boat"]
    assert kinds_named("What are the rates on all loans?") == []
