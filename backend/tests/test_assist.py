"""The answer flow (saarthi/assist): what the customer may see before the model has finished, and why it is right.
No real model: replies are scripted, page data comes from the test site."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from saarthi import assistant
from saarthi.agent.ledger import EvidenceLedger
from saarthi.assist import gather
from saarthi.assist.gate import Context, Gate, named_in, normalize
from saarthi.assist.service import Assistant
from saarthi.assist.shelf import visits_a_year
from saarthi.assistant import AskRequest
from saarthi.domain import AnswerStatus, Chunk, Intent, Lang, Sentence
from saarthi.factsheets import governance as gov
from saarthi.factsheets.governance import ANNUAL_FEE, FOREX, WAIVER_LATER, Ruling, Stated
from saarthi.factsheets.store import Sheet
from saarthi.providers.llm import FakeLLM, LLMResult, OpenAICompatLLM
from tests.conftest import make_settings

SRC = Path(assistant.__file__).parent
SITE = "https://www.au.bank.in"


def sheet(name: str, only_for: str = "") -> Sheet:
    slug = name.lower().replace(" ", "-")
    return Sheet(id=f"card.{slug}", name=name, family="credit_card", kind="card", url=f"{SITE}/{slug}", only_for=only_for)


VETTA, PLUS, ALTURA, IXIGO, NRI = (
    sheet("Vetta Credit Card"),
    sheet("Altura Plus Credit Card"),
    sheet("Altura Credit Card"),
    sheet("ixigo AU Credit Card"),
    sheet("AU Traverse Credit Card", "NRIs"),
)
CARDS = [VETTA, PLUS, ALTURA, IXIGO, NRI]


def source(text: str, url: str = f"{SITE}/cards", title: str = "Credit Cards") -> tuple[Sentence, Chunk]:
    s = Sentence(id=f"{abs(hash((text, url)))}", text=text)
    return s, Chunk(id=s.id, page_id=url, url=url, title=title, section="", text=text, sentences=[s])


def ruling(product: Sheet, attribute: str, **by_doc: float) -> Ruling:
    docs = {"mitc": "MITC", "soc": "Schedule of Charges"}
    says = []
    for doc, value in by_doc.items():
        s, c = source(f"{product.name} | spend ₹{value:.0f} in a year to waive the annual fee", f"{SITE}/{doc}.pdf", docs[doc])
        says.append(Stated(value, gov.DISCLOSURE, docs[doc], None, s, c))
    return Ruling(product, attribute, says)


def gate(*sources: str, **ctx) -> Gate:  # type: ignore[no-untyped-def]
    ledger = EvidenceLedger()
    for text in sources:
        ledger.add_source(*source(text))
    base = {"question": "Tell me about AU credit cards", "about": "AU credit cards", "lang": "en", "trusted_link": lambda _u: True, "products": CARDS}
    return Gate(ledger, Context(**{**base, **ctx}))


# ---------------------------------------------------------------- the gate: whole claims, checked, then shown
def test_nothing_is_shown_before_its_sentence_and_source_are_complete() -> None:
    g = gate("Altura Credit Card annual fee: ₹199 + GST")
    assert g.feed("The Altura Credit Card costs ₹199") == ""
    assert g.feed(" + GST a year.") == ""  # its source has not come yet
    assert g.feed(" [S1") == ""
    assert g.feed("] Next") == "The Altura Credit Card costs ₹199 + GST a year. [1] "
    assert g.close() == ""  # "Next" states nothing and has no source


def test_an_invented_figure_is_held_back_and_the_rest_is_shown() -> None:
    g = gate("Altura Credit Card annual fee: ₹199 + GST", "Altura Credit Card foreign currency markup 3.49%")
    out = g.feed("The Altura Credit Card costs ₹299 a year [S1]. Its foreign currency markup is 3.49% [S2].\n") + g.close()
    assert "299" not in out and "3.49%" in out
    assert [h.text for h in g.held] and g.held_first


def test_a_condition_travels_with_its_claim() -> None:
    """A sentence without a source waits for the next one, so "it is free" never appears without its condition."""
    g = gate("Altura Credit Card: annual fee ₹199, waived on spends of ₹40,000 in a year")
    assert g.feed("You may not have to pay the Altura fee. ") == ""
    out = g.feed("It is waived if you spend ₹40,000 in a year [S1].\n")
    assert out.startswith("You may not have to pay") and "₹40,000" in out


def test_a_later_sentence_may_not_contradict_an_earlier_one() -> None:
    g = gate("Altura Credit Card annual fee ₹199", "Altura Credit Card annual fee ₹499 for add-on variants")
    out = g.feed("The Altura annual fee is ₹199 [S1].\nThe Altura annual fee is ₹499 [S2].\n")
    assert "₹199" in out and "₹499" not in out
    assert any("contradicts" in p for h in g.held for p in h.problems)


def test_a_disputed_figure_is_never_chosen() -> None:
    r = ruling(VETTA, WAIVER_LATER, mitc=150000, soc=300000)
    g = gate("Vetta Credit Card: annual fee waived on annual spends of ₹3,00,000", rulings=[r], asked=[VETTA])
    out = g.feed("The Vetta fee is waived if you spend ₹3,00,000 in a year [S1].\n") + g.close()
    assert "₹1,50,000" in out and "₹3,00,000" in out and "differ" in out and "MITC" in out
    assert len(g.citations()) == 2
    both = gate(rulings=[r], asked=[VETTA])
    for s in r.sources():
        both.ledger.add_source(s.sentence, s.chunk)
    text = "For the Vetta fee waiver AU's documents differ: ₹1,50,000 in a year in one and ₹3,00,000 in the other [S1][S2].\n"
    assert both.feed(text).startswith("For the Vetta")  # said by the model itself: shown as written


def test_a_disputed_figure_in_a_table_gets_both_values() -> None:
    r = ruling(VETTA, WAIVER_LATER, mitc=150000, soc=300000)
    g = gate("Vetta: fee waived on spends of ₹3,00,000 a year", "Altura Plus: fee waived on spends of ₹80,000 a year", rulings=[r])
    table = "| Card | Fee waived on yearly spends of |\n|---|---|\n| Vetta | ₹3,00,000 [S1] |\n| Altura Plus | ₹80,000 [S2] |\n"
    assert g.feed(table) == ""  # a table is judged whole
    out = g.feed("\n") + g.close()
    assert "₹1,50,000/₹3,00,000" in out and "₹80,000" in out and "differ" in out


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("The ixigo AU Credit Card has the lowest forex markup, 0% [S1].", True),
        ("The Vetta Credit Card has the lowest forex markup, 2.99% [S2].", False),
        ("Vetta has a lower forex markup than Altura Plus: 2.99% [S2] and 3.49% [S3].", True),
        ("Altura Plus has a lower forex markup than Vetta: 3.49% [S3] and 2.99% [S2].", False),
    ],
)
def test_rankings_come_from_the_figures(text: str, ok: bool) -> None:
    figures = {(IXIGO.id, FOREX): 0.0, (VETTA.id, FOREX): 2.99, (PLUS.id, FOREX): 3.49}
    g = gate("ixigo AU Credit Card: zero forex mark-up 0%", "Vetta forex markup 2.99%", "Altura Plus forex markup 3.49%", figures=figures)
    assert bool(g.feed(text + "\n").strip()) is ok


def test_a_suggested_card_for_a_closed_group_says_so() -> None:
    g = gate("AU Traverse Credit Card forex markup 0.99%", choosing=True)
    out = g.feed("The Traverse Credit Card has a 0.99% forex markup [S1].\n") + g.close() + g.owed()
    assert "only for NRIs" in out


def test_the_right_source_replaces_the_line_next_to_it() -> None:
    g = gate(
        "Interest on card loans varies between 11.50% to 22% p.a.", "Xpress Loan interest charges: 11.50% to 22% p.a.", question="Xpress Loan interest rate?"
    )
    out = g.feed("Xpress Loan interest is 11.50% to 22% p.a. [S1].\n")
    assert out and not g.held and "[S2]" in g.shown[0]


def test_a_figure_counts_only_in_its_own_unit() -> None:
    g = gate("A flat rate applies to balances below ₹750 Crores", "A late fee of ₹1.5 lakh applies")
    assert g.feed("A late fee of ₹750 applies to balances [S1].\n") == ""
    assert g.feed("A late fee of ₹1,50,000 applies [S2].\n")


def test_free_and_zero_are_the_same_fee() -> None:
    g = gate("Membership Fee | ixigo | NIL", products=[IXIGO])
    assert "₹0" in g.feed("The ixigo card has a yearly fee of ₹0 [S1].\n")


def test_ids_are_read_however_they_are_written() -> None:
    assert normalize("a [S1, T2] b 【S3】 c [S5–S7]") == "a [S1][T2] b [S3] c [S5][S6][S7]"
    assert [s.name for s in named_in(CARDS, "Altura Plus or Vetta")] == [PLUS.name, VETTA.name]


@pytest.mark.parametrize(
    ("value", "n"),
    [
        ("2 complimentary domestic lounge visits every quarter", 8),
        ("16 complimentary domestic lounge accesses annually (4 per quarter)", 16),
        ("1 international lounge visit every year", 1),
        ("Complimentary visits to domestic airport lounges", None),
    ],
)
def test_lounge_visits_a_year(value: str, n: int | None) -> None:
    assert visits_a_year(value) == n


# ---------------------------------------------------------------- which document governs
def test_a_charge_document_outranks_a_page_and_a_new_edition_replaces_the_old() -> None:
    def stated(value: float, name: str, day: int) -> Stated:
        s, c = source(f"fee {value}", f"{SITE}/{name}")
        return Stated(value, gov.rank_of(c.url), gov.series_of(c.url), datetime(2026, 1, day), s, c)

    old, new, soc, page = stated(100, "mitc-v1.pdf", 1), stated(200, "mitc-v2.pdf", 2), stated(200, "schedule-of-charges-cc.pdf", 1), stated(300, "vetta", 9)
    (r,) = gov.settle([(VETTA, ANNUAL_FEE, s) for s in (old, new, soc, page)])
    assert r.values == [200.0] and not r.unresolved and [s.value for s in r.outranked] == [300]
    other = stated(249, "schedule-of-charges-cc.pdf", 3)
    (r,) = gov.settle([(VETTA, ANNUAL_FEE, s) for s in (new, other)])  # the later date does not decide between two kinds of document
    assert r.unresolved and r.values == [200.0, 249.0]


def test_rows_of_a_charge_document() -> None:
    row = "Annual/Renewal Fee | Cards: Altura | Cards: ₹ 199 | Cards: Vetta & Altura Plus | Cards: ₹ 2,999"
    assert [(s.name, a, v) for s, a, v in gov.read_row(CARDS, row)] == [
        (ALTURA.name, ANNUAL_FEE, 199.0),
        (VETTA.name, ANNUAL_FEE, 2999.0),
        (PLUS.name, ANNUAL_FEE, 2999.0),
    ]
    assert gov.read_row(CARDS, "Annual/Renewal Fee | Cards: Vetta | Cards: ₹ 49 per month") == []  # not a yearly fee


# ---------------------------------------------------------------- one question from start to finish
async def ask(rt, script: list, question: str, **kw):  # type: ignore[no-untyped-def]
    rt.llm = FakeLLM(tool_script=script)
    seen: list[dict] = []

    async def emit(x: dict) -> None:
        seen.append(x)

    a = Assistant(rt)
    ans = await a.ask(AskRequest(question=question, session_id=kw.pop("session_id", "t1"), **kw), emit)
    return ans, seen, rt.llm


def sid_of(llm_or_text: str, words: str) -> str:
    return next(ln.split("]")[0][1:] for ln in llm_or_text.split("\n") if ln.startswith("[S") and words in ln)


async def evidence_text(rt, question: str) -> str:  # type: ignore[no-untyped-def]
    a = Assistant(rt)
    q = await gather.read(question, Lang.EN, {}, a.shelf, None)
    _, cfg = await rt.config.active()
    return (await gather.evidence(q, a.shelf, a.retriever, a.pages, cfg, rt.settings.context_k)).text


QUESTION = "Tell me about overdue interest on a personal loan and how it is charged"


async def test_one_call_and_the_text_is_streamed(indexed) -> None:  # type: ignore[no-untyped-def]
    sid = sid_of(await evidence_text(indexed, QUESTION), "Overdue interest")
    ans, seen, llm = await ask(indexed, [f"AU charges overdue interest of 3% per month on the outstanding amount [{sid}]."], QUESTION)
    assert ans.status == AnswerStatus.ANSWERED and ans.verified and "3% per month" in ans.text and len(llm.calls) == 1
    shown = "".join(x["text"] for x in seen if x["type"] == "text")
    assert shown.strip() == ans.text and ans.timings_ms["first_text"] >= 0
    assert ans.citations[0].url.endswith("/personal-loan") and "sources" in [x["type"] for x in seen]


async def test_a_wrong_first_sentence_is_written_again_and_never_shown(indexed) -> None:  # type: ignore[no-untyped-def]
    sid = sid_of(await evidence_text(indexed, QUESTION), "Overdue interest")
    script = [f"AU charges overdue interest of 9% per month [{sid}].", f"AU charges overdue interest of 3% per month [{sid}]."]
    ans, seen, llm = await ask(indexed, script, QUESTION)
    assert "3% per month" in ans.text and ans.verified and len(llm.calls) == 2
    assert "9%" not in json.dumps(seen, ensure_ascii=False)


async def test_a_detail_that_stays_wrong_is_left_out_and_the_customer_is_told(indexed) -> None:  # type: ignore[no-untyped-def]
    sid = sid_of(await evidence_text(indexed, QUESTION), "Overdue interest")
    ans, seen, llm = await ask(indexed, [f"AU charges overdue interest of 3% per month [{sid}]. A late fee of ₹750 is added each month [{sid}].\n"], QUESTION)
    assert "750" not in json.dumps(seen, ensure_ascii=False) and "750" not in ans.text
    assert "could not be confirmed" in ans.text and not ans.verified and len(llm.calls) == 1


async def test_a_lookup_takes_a_second_call(indexed) -> None:  # type: ignore[no-untyped-def]
    q = "Please explain what an EMI would be if somebody borrows ₹5 lakh at 12% for 3 years"
    call = {"tool_calls": [{"id": "1", "function": {"name": "calc_emi", "arguments": json.dumps({"principal": 500000, "annual_rate_pct": 12, "months": 36})}}]}
    ans, seen, llm = await ask(indexed, [call, "The EMI would be about ₹16,607 a month [T1]."], q)
    assert "16,607" in ans.text and len(llm.calls) == 2 and ans.cards
    assert "calculating" in [x.get("stage") for x in seen]


@pytest.mark.parametrize(
    ("word", "intent"),
    [
        ("@ACCOUNT", Intent.SECURE_CHANNEL),
        ("@DO_IT", Intent.SECURE_CHANNEL),
        ("@COMPLAINT", Intent.SECURE_CHANNEL),
        ("@OFF_TOPIC", Intent.OUT_OF_SCOPE),
        ("@PRIVACY", Intent.GREETING),
    ],
)
async def test_a_word_from_the_model_gives_the_fixed_reply(indexed, word: str, intent: Intent) -> None:  # type: ignore[no-untyped-def]
    ans, seen, _ = await ask(indexed, [word], "Somebody phoned me about something with the bank account and it felt strange")
    assert ans.intent == intent and "@" not in ans.text and not [x for x in seen if x["type"] == "text"]


async def test_nothing_found_is_looked_up_once_before_it_is_said(indexed) -> None:  # type: ignore[no-untyped-def]
    ans, _, llm = await ask(indexed, ["@NOT_FOUND", "@NOT_FOUND"], "Which colour is the carpet in the AU branch at Jaipur airport")
    assert ans.status == AnswerStatus.NOT_FOUND and len(llm.calls) == 2


async def test_a_model_failure_ends_in_the_closest_pages_not_an_error(indexed) -> None:  # type: ignore[no-untyped-def]
    ans, _, _ = await ask(indexed, [], QUESTION)  # placeholder reply, then a model that fails

    class Down(FakeLLM):
        async def chat(self, *a, **k):  # type: ignore[no-untyped-def]
            raise httpx.ConnectError("down")

    indexed.llm = Down(tool_script=["x"])
    a = Assistant(indexed)
    ans = await a.ask(AskRequest(question=QUESTION + " please", session_id="t9"))
    # it says that Saarthi is busy: no reply from the model is no sign that AU does not publish the answer
    assert ans.status == AnswerStatus.SEARCH_ONLY and "try again" in ans.text and "couldn't find" not in ans.text and ans.search_results


async def test_plain_rate_and_sum_questions_need_no_model(indexed) -> None:  # type: ignore[no-untyped-def]
    for q in ("FD rates", "EMI for 5 lakh at 12% for 3 years", "₹2 lakh FD for 18 months"):
        ans, _, llm = await ask(indexed, ["never used"], q, session_id=q)
        assert ans.status == AnswerStatus.ANSWERED and ans.verified and not llm.calls, q
    ans, _, llm = await ask(indexed, ["never used"], "and for senior citizen?", session_id="₹2 lakh FD for 18 months")
    assert not llm.calls and "7.75" in ans.text


async def test_what_the_model_sees_puts_instructions_first_and_unchanged(indexed) -> None:  # type: ignore[no-untyped-def]
    """The provider's prompt cache works on the unchanged beginning."""
    _, _, one = await ask(indexed, ["@OFF_TOPIC"], QUESTION, session_id="a")
    _, _, two = await ask(indexed, ["@OFF_TOPIC"], "Explain how savings interest is credited to somebody's account", session_id="b")
    assert one.calls[0]["messages"][0] == two.calls[0]["messages"][0]
    assert one.calls[0]["messages"][1]["content"].endswith(QUESTION)


async def test_a_repeated_question_comes_from_the_cache(indexed) -> None:  # type: ignore[no-untyped-def]
    sid = sid_of(await evidence_text(indexed, QUESTION), "Overdue interest")
    await ask(indexed, [f"AU charges overdue interest of 3% per month [{sid}]."], QUESTION, session_id="c1")
    ans, _, llm = await ask(indexed, ["never used"], QUESTION, session_id="c2")
    assert "3% per month" in ans.text and not llm.calls


async def test_a_worked_out_sum_is_remembered_for_the_next_question(indexed) -> None:  # type: ignore[no-untyped-def]
    call = {"tool_calls": [{"id": "1", "function": {"name": "calc_emi", "arguments": json.dumps({"principal": 500000, "annual_rate_pct": 12, "months": 36})}}]}
    await ask(
        indexed, [call, "The EMI would be about ₹16,607 a month [T1]."], "Please explain what an EMI would be if somebody borrows ₹5 lakh at 12% for 3 years"
    )
    _, _, llm = await ask(indexed, ["@OFF_TOPIC"], "and what changes if somebody takes longer to pay it back?")
    said = llm.calls[0]["messages"][-1]["content"]
    assert "LAST CALCULATION" in said and "calc_emi" in said and "500000" in said


# ---------------------------------------------------------------- reading a streamed reply
def _sse(*events: dict) -> bytes:
    return b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in events) + b"data: [DONE]\n\n"


async def test_the_provider_stream_gives_text_then_the_whole_result(tmp_path: Path) -> None:
    replies = [
        httpx.Response(503),
        httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"content": "Hel"}}]},
                {"choices": [{"delta": {"content": "lo"}, "finish_reason": "stop"}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c", "function": {"name": "loan_", "arguments": '{"a"'}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "rate", "arguments": ": 1}"}}]}}]},
                {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "prompt_tokens_details": {"cached_tokens": 4}}},
            ),
        ),
    ]
    sent: list[dict] = []

    def handler(r: httpx.Request) -> httpx.Response:
        sent.append(json.loads(r.content))
        return replies.pop(0)

    s = make_settings(tmp_path, llm_provider="openai_compat", llm_api_key="k", llm_base_url="https://llm.test/v1")
    llm = OpenAICompatLLM(s)
    llm._client = httpx.AsyncClient(base_url=s.llm_base_url, transport=httpx.MockTransport(handler))
    got = [p async for p in llm.stream([{"role": "user", "content": "q"}], model="m", timeout=5)]
    end = got[-1]
    assert got[:-1] == ["Hel", "lo"] and isinstance(end, LLMResult) and end.text == "Hello" and end.cached_tokens == 4
    assert [(c.name, c.arguments) for c in end.tool_calls] == [("loan_rate", {"a": 1})]
    assert len(sent) == 2 and sent[1]["stream"] is True  # a lost first request is sent once more


# ---------------------------------------------------------------- Hindi and Hinglish read without a model
@pytest.mark.parametrize(
    ("question", "plain"),
    [
        ("सेविंग्स अकाउंट की ब्याज दरें क्या हैं?", True),
        ("10 lakh ka home loan 20 saal ke liye 9% par EMI kitni hogi?", True),
        ("₹5 लाख की 2 साल की एफडी पर कितना मिलेगा?", True),
        ("क्या मेरी दादी एफडी पर लोन ले सकती हैं?", False),  # words the list does not have: the model reads it
        ("mujhe FD nahi chahiye, savings ka rate batao", False),
    ],
)
def test_plain_questions_in_hindi_and_hinglish(question: str, plain: bool) -> None:
    from saarthi.lang import detect_lang

    assert gather._plain(question, detect_lang(question)) is plain


def test_no_word_of_the_list_was_read_as_a_yaml_value() -> None:
    from saarthi.lang import _lexicon, hinglish_to_english

    assert not {"True", "False", "None"} & set(_lexicon().values())
    assert "lakh high interest FD" in hinglish_to_english("₹5 लाख की ज्यादा ब्याज वाली एफडी।")


def test_what_they_say_of_themselves_may_be_used() -> None:
    from saarthi.assist.service import _about_them

    assert _about_them("My salary is ₹95,000 a month and I am 34. I want a loan of ₹20 lakh") == {"age": 34, "monthly_income": 95_000}
    assert _about_them("I earn ₹12 lakh a year") == {}  # not a month's income


# --- what a review of the answers found: half-true sentences, lists, highest rate ---------------------------------------
@pytest.mark.parametrize(
    ("claim", "source_text", "ok"),
    [
        ("Lounge access is free for all cardholders", "Enjoy 16 lounge visits a year", False),
        ("There is no upper limit on cashback", "Earn 2% cashback on groceries", False),
        ("The annual fee is waived", "Annual fee waived on spends of ₹1,50,000 in a year", False),
        ("The annual fee is waived if you spend ₹1,50,000 in a year", "Annual fee waived on spends of ₹1,50,000 in a year", True),
        ("A score of 620 does not guarantee approval", "A low score makes a loan harder to get", True),
        ("Interest is tax-free in UAE", "Interest is tax-free in India", False),
        ("No income proof is needed up to ₹10 lakh", "No income proof required for loans up to ₹10 lakh", True),
    ],
)
def test_a_claim_is_no_wider_than_its_source(claim: str, source_text: str, ok: bool) -> None:
    from saarthi.assist import scope

    assert (scope.problems(claim, source_text) == []) is ok


@pytest.mark.parametrize(
    ("question", "family"),
    [
        ("Which credit cards does AU Bank offer?", "credit_card"),
        ("AU ke paas kaun kaun se credit card hain?", "credit_card"),
        ("एयू बैंक के कौन कौन से क्रेडिट कार्ड हैं", "credit_card"),
        ("What debit cards does AU have?", "debit_card"),
        ("which credit card is best for travel", ""),  # a need makes it a choice
        ("which credit cards are lifetime free", ""),
        ("What are credit card charges", ""),
    ],
)
def test_only_a_plain_request_gets_the_whole_list(question: str, family: str) -> None:
    from saarthi.assist import lists

    assert lists.asked(question) == family


@pytest.mark.parametrize(
    ("question", "product"),
    [
        ("Which is the highest FD rate AU offers right now and for how long?", "fd"),
        ("highest RD rate?", "rd"),
        ("best rate for ₹5 lakh FD", None),
        ("highest rate on NRE FD", None),
        ("highest FD rate for 1 year", None),
    ],
)
def test_the_highest_rate_is_read_from_the_table(question: str, product: str | None) -> None:
    from saarthi.rag import rate_overview

    assert rate_overview.top_rate_asked(question) == product


def test_the_letters_rs_inside_a_word_are_no_rupees() -> None:
    from saarthi.rag.verify import number_values

    assert number_values("AU offers 27 credit cards")[1] == set()
    assert 27.0 in number_values("Rs 27 a month")[1]
