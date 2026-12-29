# AU Saarthi answer standard

What a good answer contains and which part of the code guarantees it. The flow itself is in [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Principles

1. **Evidence first.** Every fact comes from a cited sentence on an AU page.
2. **The model words the answer, code does the sums.** Rates come from AU's own table rows and every worked-out figure from a
   calculator. The model never does arithmetic.
3. **Direct answer first.** One sentence answers the question; conditions follow.
4. **Show the working.** A calculation shows its inputs, the rate row it used (cited), the method and its assumptions.
5. **No answer is written for one question.** Tables are found from their structure, and the calculators work on any tenure or
   slab table. Settings hold search hints and AU's own page addresses, never answers.
6. **Fail safe.** A line that fails its check is left out. If nothing passes, Saarthi says it could not find the answer and shows
   the closest pages.

## 2. Answer by question type

| Question | Answer | Model used |
| --- | --- | --- |
| "What are the rates / slabs?" | The range and effective date, then the complete table | No |
| Rate at a tenure, maturity, EMI with a rate | The figure, the row it came from, a calculator | No |
| "₹20,000 a month: how much to deposit?", "how long to double ₹5 lakh?", "how much a month for ₹5 lakh in 3 years?" | The amount or time, and the table by tenure | No |
| Savings or FD, FD or RD | Both sums for the same amount and period | No |
| Several people or deposits | One calculation for each, at the rate for their age | Yes |
| "Interest in the first year" | The year's own figure from the yearly breakdown | Yes |
| "How much loan on my salary?" | A comfortable and an upper estimate; the salary is never the loan amount | Yes |
| "Which card is best for…?" | A pick from every product of the kind, its cost, one alternative | Yes |
| Tax on NRE, NRO or FCNR deposits | That product's own rule | Yes |
| A payment that failed, is pending or went to the wrong person | What AU's policy says about it, what to do, the official channels | Yes |
| Someone asks for an OTP, or money left without the customer | What to do now, and the channels to report it | Yes |
| Lost card, distress, attack | A fixed reply at once | No |
| Balance, transfer, account action | AU's own secure channels; nothing is done or claimed | Only to understand it |

## 3. Calculations

- **Fixed deposit**: the rate of the band that contains the tenure. Compounding follows AU's published yearly yield, else quarterly,
  and this is stated. Whole periods compound; a part-period earns simple interest.
- **Recurring deposit**: each instalment compounds quarterly from its deposit month.
- **Monthly payout**: AU's own monthly-payout rate where it is published.
- **Savings**: each part of the balance earns its own slab's rate.
- **Loans**: AU's published average rate for that loan and quarter, with the range; the customer's own rate is set at approval.

A rate may be used in a sum only if AU publishes it or the customer gave it.

## 4. Checks on every sentence

- its source exists and is about the product named;
- every number is in that source or in a calculation, with the right unit;
- "lowest", "highest" and "more than" hold for the real figures;
- "highest" is checked against the whole rate table, not the one row that was read;
- words that widen a claim ("all cardholders", "no limit", "guaranteed", "exempt", "waived") need their own backing in the source,
  because a sentence with the right figure can still be half true;
- a calculator's internal output line is never shown to a customer;
- it does not contradict what was already shown;
- no promise, no pressure, no claim of having done something;
- the reply is in the customer's language.

## 5. Adding something new

- A new rate table needs no code: rows are stored as `Column: value` sentences and found by their structure.
- A new calculation is a function in `calculators/`, an entry in `calculators/registry.py`, and a line in `agent/router.py` saying when to
  offer it.
- If the right page is not found because it uses other words than customers do, add a `companion_searches` entry in
  `data/runtime_config.yaml`.
- Add a test with the question that showed the need.
