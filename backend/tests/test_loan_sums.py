"""Wrong answers found by the 300-question run (24 Dec 2026): scam calls, broken links, and loan sums whose amount is
not the loan (a monthly budget, a salary, a down payment, a follow-up on the last EMI)."""

from __future__ import annotations

import pytest

from saarthi.config import DATA_DIR
from saarthi.domain import Card, Lang
from saarthi.ingest.site import load_rules
from saarthi.ops.config_store import default_config
from saarthi.rag import account_list
from saarthi.rag import loan_sums as ls
from saarthi.rag import rate_overview as ro
from saarthi.rag import tool_fastpaths as tf
from saarthi.rag.claims import check_claims
from saarthi.rag.router import route
from saarthi.rag.verify import number_values, product_mismatch

CFG = default_config()


@pytest.mark.parametrize(
    "q",
    [
        "Someone called asking for my OTP to update KYC",
        "Someone is asking for my OTP. Should I share it?",
        "Bank se call aaya, OTP maang rahe hain",
        "KYC update ke liye link aaya hai SMS mein, OTP maang raha hai",
        "किसी ने फ़ोन करके OTP माँगा, क्या बता दूँ?",
        "Can I share my OTP with the bank executive?",
    ],
)
def test_someone_asking_for_a_code_is_warned(q):
    d = route(q, CFG)
    assert d.secure_intent and d.secure_intent["id"] == "otp_scam", q


@pytest.mark.parametrize(
    "q",
    [
        "What documents are needed for KYC?",
        "How do I update my mobile number?",
        "mobile number kaise update karein?",
        "What is an OTP?",
        "KYC ke liye kaunse documents maange jaate hain?",
        "The app is asking for my OTP again and again",
        "How do I set my debit card PIN?",
    ],
)
def test_ordinary_questions_are_not_called_a_scam(q):
    d = route(q, CFG)
    assert not d.secure_intent or d.secure_intent["id"] not in ("otp_scam", "account_specific"), q


def test_a_shared_otp_is_still_fraud():
    assert route("I shared my OTP with a caller and money was deducted", CFG).secure_intent["id"] == "fraud"


def test_a_startup_is_not_sent_to_the_personal_account_finder():
    assert route("I am launching a startup. Is there an account for me?", CFG).journey is None
    assert route("Which savings account is right for me?", CFG).journey == "open_account"


def test_a_malformed_link_is_untrusted_not_an_error():
    site = load_rules(str(DATA_DIR / "site.yaml"))
    assert site.is_trusted_link("https://[cybercrime.gov.in") is False
    assert site.is_trusted_link("https://www.au.bank.in/personal-banking") is True


@pytest.mark.parametrize(
    ("q", "emi"),
    [
        ("I can pay ₹20,000 a month. How big a home loan can I get?", 20_000),
        ("Main 15,000 mahina de sakta hoon, kitna personal loan milega?", 15_000),
        ("मैं हर महीने ₹10,000 दे सकता हूँ, कितना लोन मिलेगा?", 10_000),
        ("EMI for a ₹20,000 loan for 2 years", None),
        ("How much RD can I get if I pay ₹5,000 a month?", None),
        ("My salary is ₹50,000 a month, how much loan can I get?", None),
    ],
)
def test_a_monthly_budget_is_not_the_loan(q, emi):
    assert ls.budget_asked(q) == emi


@pytest.mark.parametrize(
    ("q", "income"),
    [
        ("My salary is ₹60,000. How much EMI can I afford?", 60_000),
        ("Salary 40000 hai, kitni EMI bhar sakta hoon?", 40_000),
        ("What is the EMI on ₹60,000?", None),
    ],
)
def test_a_salary_is_not_the_loan(q, income):
    assert ls.afford_asked(q) == income


@pytest.mark.parametrize(
    ("q", "kind"),
    [
        ("EMI on a ₹15 lakh loan against property for 10 years", "lap"),
        ("gold loan 2 lakh 1 year EMI", "gold"),
        ("गोल्ड लोन 2 लाख की EMI", "gold"),
        ("₹8 lakh car loan for 5 years", "car"),
        ("ghar ke liye loan", "home"),
        ("bike loan 1 lakh", "two_wheeler"),
        ("₹2 lakh for 2 years", None),
        ("scared of carrying debt", None),
    ],
)
def test_loan_type(q, kind):
    assert tf.loan_type_of(q) == kind


def test_the_words_around_a_loan_are_not_its_type():
    assert product_mismatch("fd pe loan kitna milega", "Overdraft against Fixed Deposit") is None
    assert product_mismatch("home or personal loan rate", "Personal Loan interest") is None


def _sess(*sums):
    return {"emis": [dict(zip(("principal", "rate", "months"), s, strict=True)) for s in sums], "emi_last": True}


async def _ask(q, sess, slots=None):
    class Reader:
        async def chunks(self, url):
            return []

    return await ls.answer(Reader(), {}, q, q, sess, slots, Lang.EN)


async def test_follow_ups_use_the_last_sums():
    sess = _sess((500_000, 12.0, 36), (500_000, 12.0, 60))
    a = await _ask("How much do I save in the shorter one?", sess)
    # 3 years: 97,858 interest; 5 years: 1,67,333
    assert "₹69,4" in a.text and "3 years" in a.text
    b = await _ask("What is the total interest?", sess)
    assert "₹1,67,3" in b.text
    assert await _ask("What is the total interest on a fixed deposit?", sess) is None
    sess["emi_last"] = False
    assert await _ask("What is the total interest?", sess) is None  # the talk has moved on


async def test_down_payment_is_taken_off_the_price():
    a = await _ask("2 lakh down payment kar du to?", _sess((800_000, 12.0, 60)))
    assert "₹6,00,000" in a.text


async def test_running_emis_are_taken_off():
    sess: dict = {}
    assert "₹24,000" in (await _ask("My salary is ₹60,000. How much EMI can I afford?", sess)).text
    assert "₹14,000" in (await _ask("I already pay ₹10,000 EMI", sess)).text


def test_remember_keeps_two_different_sums():
    from saarthi.domain import Answer, AnswerStatus, Intent

    def ans(p):
        d = {"inputs": {"principal": p, "annual_rate_pct": 12, "months": 12}, "summary": {"emi": 1}}
        return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=Lang.EN, text="", cards=[Card(type="calc_result", data=d)])

    sess: dict = {}
    for p in (1, 2, 2, 3):
        ls.remember(sess, ans(p))
    assert [e["principal"] for e in sess["emis"]] == [2, 3]


def test_a_crore_size_fd_uses_the_bulk_rates():
    assert ro.bulk_rate_asked("I have ₹4 crore. What FD rate will I get?") == 40_000_000
    assert ro.bulk_rate_asked("FD rate for ₹4 lakh") is None
    assert ro.bulk_rate_asked("Loan against ₹4 crore FD rate") is None


@pytest.mark.parametrize(
    ("q", "last", "want"),
    [
        ("Which savings accounts does AU offer?", None, ("savings", False)),
        ("AU mein kaun kaun se savings account hain?", None, ("savings", False)),
        ("Which current accounts have zero balance?", None, ("current", True)),
        ("Which of them have no minimum balance?", "savings", ("savings", True)),
        ("Which of them have no minimum balance?", None, None),
        ("Which savings account is best for me?", None, None),
        ("What is the savings account interest rate?", None, None),
        ("What is the minimum balance in a savings account?", None, None),
        ("Which savings account is there for students?", None, None),
    ],
)
def test_account_list_question(q, last, want):
    assert account_list.asked(q, last) == want


@pytest.mark.parametrize("q", ["Are you storing my questions?", "Is this chat recorded?", "kya mera chat save hota hai?", "क्या मेरी बातें रिकॉर्ड होती हैं?"])
def test_what_is_kept_is_our_own_statement(q):
    assert route(q, CFG).privacy


@pytest.mark.parametrize("q", ["Is my money safe with AU?", "Do you keep lockers?", "Will you share the FD rates?"])
def test_other_questions_are_not_about_the_chat(q):
    assert not route(q, CFG).privacy


async def test_a_topic_change_ends_the_budget():
    from saarthi.domain import Answer, AnswerStatus, Intent

    sess: dict = {"loan_ask": {"kind": "budget", "emi": 20_000, "loan_type": "home", "months": None, "rate": None}}
    ls.remember(sess, Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=Lang.EN, text="FD rates"))
    assert await _ask("and for 3 years?", sess) is None


def test_an_income_with_a_loan_question_is_remembered():
    assert ls.income_loan_asked("I earn ₹45,000 a month. How much home loan can I get?") == 45_000
    assert ls.income_loan_asked("EMI on ₹45,000 loan") is None


def test_joining_words_and_atm_cards_do_not_block_an_answer():
    assert product_mismatch("Is there loan for farmers", "Agri Business Credit") is None
    src = {"S1": "Debit Card: a basic ATM-cum-debit card is issued"}
    assert not check_claims("हाँ, BSBDA में एटीएम कार्ड मिलता है। [S1]", card=None, sources=src, context={"S1": "BSBDA"}, neighbours={}, question="एटीएम कार्ड?", lang="hi")


async def test_a_month_is_not_a_one_month_loan():
    sess: dict = {}
    assert await _ask("I earn ₹45,000 a month. How much home loan can I get?", sess) is None  # the planner answers it
    assert sess["loan_ask"]["months"] is None and sess["loan_ask"]["loan_type"] == "home"


def test_a_letter_o_typed_for_a_zero_is_read_as_a_zero():
    assert 75_000.0 in number_values("Core: INR 75,00O")[1]
    assert product_mismatch("rehdi patri wale ko kitna loan milta hai", "PM SVANidhi") is None


def test_an_fd_that_cannot_be_closed_early():
    assert ro.non_callable_asked("Is there an FD with a higher rate if I cannot withdraw early?")
    assert ro.non_callable_asked("non-callable FD ka rate kya hai?")
    assert not ro.non_callable_asked("What is the FD rate for 2 years?")
    assert not ro.non_callable_asked("Can I close my FD early?")


async def _after_emi(q: str, lang: Lang = Lang.EN, months: int = 24):
    sess = {"emis": [{"principal": 500000.0, "rate": 17.03, "months": months}, {"principal": 500000.0, "rate": 19.59, "months": months}], "emi_last": True}
    return await ls.answer(None, default_config(), q, q, sess, None, lang)


async def test_less_is_about_money_only_when_the_question_says_so():
    assert await _after_emi("Which has less paperwork?") is None
    assert await _after_emi("Which is more popular?") is None
    assert "14,8" in (await _after_emi("Which costs less interest?")).text
    assert "14,8" in (await _after_emi("How much do I save?")).text


async def test_the_same_loan_at_a_rate_the_customer_names():
    a = await _after_emi("7.99% rate mil jaye to?", Lang.HINGLISH)
    assert a is not None and any(c.data["summary"]["emi"] == pytest.approx(22611, abs=5) for c in a.cards if c.type == "calc_result")


async def test_salary_against_the_emi_just_shown():
    assert "tight" in (await _after_emi("salary 60 hazaar hai, chalega?", Lang.HINGLISH)).text
    assert (await _after_emi("My salary is ₹1,00,000, is that enough?")).text.startswith("Yes")
    assert "too much" in (await _after_emi("My salary is ₹30,000, can I manage?")).text


def test_a_goal_for_someone_else_keeps_the_target():
    from saarthi.rag import goal_fastpath as gf

    goal = {"principal": None, "target": 2000000.0, "months": 36}
    assert gf.same_goal_for("पिताजी 68 साल के हैं, उनके नाम पर करूँ तो?", goal, "senior")
    assert not gf.same_goal_for("मेरे पास 5 लाख हैं, सीनियर दर क्या है?", goal, "senior")
    assert not gf.same_goal_for("What is the tax-saver rate for seniors on an NRE account?", goal, "senior")
    assert not gf.same_goal_for("और किसके लिए?", goal, None) and not gf.same_goal_for("senior?", None, "senior")


def test_a_monthly_income_asked_as_which_fd_to_make():
    assert tf.income_target_asked("mujhe 25,000 mahina chahiye, kitni FD karni padegi?") == (25000, "month")


async def test_a_new_tenure_keeps_the_rate_the_customer_gave():
    from types import SimpleNamespace as NS

    sess = {"emis": [{"principal": 3000000.0, "rate": 8.5, "months": 240}], "emi_last": True}
    a = await ls.answer(None, default_config(), "Make it 15 years", "home loan EMI 180 months", sess, NS(loan_rate_pct=8.5, loan_type="home"), Lang.EN)
    assert a is not None and a.cards[0].data["summary"]["emi"] == pytest.approx(29542, abs=2)
    # AU's own average was used before: the published range is shown again, not one rate
    assert await ls.answer(None, default_config(), "Make it 15 years", "", sess, NS(loan_rate_pct=None, loan_type="home"), Lang.EN) is None
