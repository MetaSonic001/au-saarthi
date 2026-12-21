# AU Saarthi answer standard and response contract

This is how Saarthi turns a question into an answer, especially questions about rates, slabs, charges and "how much
will I get". It is the standard every answer path follows. The measurements behind it are in
[ANSWER_QUALITY_REPORT.md](ANSWER_QUALITY_REPORT.md).

## 1. Principles

1. **Evidence first.** Every fact comes from a cited sentence on an AU page. A table is used whole, never as a few
   stray rows.
2. **The model plans, the engine does the work.** The model decides what the answer needs: which table, which
   calculation and inputs, which conditions. It never retypes a table and never does arithmetic. Tables come from
   the source data and figures from the calculation engine. Both are rendered by generic widget components.
3. **Direct answer first.** One sentence answers the question: a yes or no, the figure, or the result reference.
   Conditions, the table and the working follow.
4. **Show the working.** Every calculation shows its inputs, the rows it used (cited), each step, the method and its
   assumptions.
5. **No special cases.** Nothing in code or prompts names a product, a rate or a question. Tables are found from
   their structure, calculations work on any slab or tenure table, and the widget renders any table.
6. **Fail safe.** If a block can't be built (unknown table, wrong kind of table, missing input) the answer is
   regenerated. If the wording fails verification twice on a rate question whose table was found, the published
   table is shown on its own. Otherwise Saarthi says it couldn't find the answer and shows the closest pages. It
   never shows a half-built answer.

## 2. Pipeline

```
question
  → PII mask → route (secure / human / troubleshoot / journey / information)
  → understand: rewrite to a product-and-facts search query; personal amounts and ages are kept out of the
    search, and an age is never read as a tenure
  → hybrid retrieval (dense + BM25, rerank, gate)
  → deterministic rate paths (FD/RD overview, rate at a tenure, maturity, RD instalments, best tenure)
  → otherwise:
      evidence.select_tables   complete source tables for the question (rebuilt across chunks)
      blocks.register          every table row, note and effective-date line gets a citable id
      LLM answer plan          answer text + blocks (table / calculation / conditions), JSON
      blocks.plan              check every block; run the calculations (rag/calc.py)
      verify_answer            citations, numbers in the cited sources, claims, policy, language
      (one regeneration with the problems; published-table fallback; quote-row fallback)
      compose                  fill {C1.total}-style references with computed values; build the cards
```

## 3. Evidence layer (`backend/src/saarthi/rag/evidence.py`)

- The extractor stores each HTML table row as one sentence, `Column: value | Column: value`. Long tables are
  split across chunks.
- `discover_tables(chunks)` puts a page's tables back together:
  - consecutive row sentences in one section that share their first column label make one table;
  - the section's "w.e.f." / "effective" line becomes the table's effective date;
  - its short sentences become notes.
- A column whose cells are long prose (a methodology paragraph repeated on every row) moves out of the grid into the
  notes, once.
- `select_tables(...)` ranks the tables on the top retrieved pages:
  - by whether the retriever touched one of the table's rows;
  - by term overlap with the question;
  - by page rank;
  - special variants (non-callable, bulk, ≥ ₹1 crore) need the question to name them.
- It returns up to four tables, with ids T1…T4.
- The answer model receives them as `TABLES`. Table rows are then removed from `SOURCES`, so each row is sent only
  once.

## 4. Response contract

The model returns JSON:

```json
{
  "answerable": true,
  "answer": "Direct answer first sentence with {C1.total} references and [S#] citations. …",
  "simple": "one plain line, no new numbers",
  "followups": ["…"],
  "action_ids": ["…"],
  "blocks": [
    {"type": "table", "table": "T1", "highlight": ["S14"]},
    {"type": "calculation", "id": "C1", "kind": "balance_interest", "table": "T1",
     "inputs": {"balance": 1100000, "days": 365, "method": "incremental"}, "cite": "S19"},
    {"type": "conditions", "items": [{"text": "…", "cite": "S20"}]}
  ],
  "card": null
}
```

| Block | Built from | Widget card | Checks |
| --- | --- | --- | --- |
| text (`answer`) | model, cited | message text | citations exist; every number is in a cited sentence; claims match their source; no advice or promises; language |
| table | the complete `SourceTable` | `table` (scrolls sideways on narrow screens, highlighted rows, source line with the effective date) | table id exists |
| calculation | `rag/calc.py` on the table's rows | `calculation`: result, inputs, rows used, "Show the working" steps, method, assumptions, source | table kind fits the calculation; inputs present; every calculation is referred to in `answer`; references are real results |
| highlighted result | the calculation result | top of the `calculation` card; `rate_highlight` in the deterministic paths | computed |
| conditions | model, one cited sentence each | `conditions` | the cite exists; the text is verified with the answer |
| comparison | model (products side by side), cited cells | `comparison` | every cell cited; claims check |
| citation | the cited sentences | numbered markers that open the evidence panel | ids exist |
| follow-ups | model | suggestion chips | at most 3, never the question just asked |

Result references are filled in after verification, so the model can't slip an uncited number into the text through
them. A reference to a calculation that doesn't exist sends the answer back for regeneration.

## 5. Calculation engine (`backend/src/saarthi/rag/calc.py`)

All rates are read from the cited table rows. Inputs come from the customer's own words.

**`balance_interest`** (a table of amount slabs):
- *Incremental* (the table's notes say so): each part of the balance earns its own slab's rate.
  `Interest = Σ (part × rate × days) / 365`.
- *Flat*: the whole balance earns its slab's rate.
- It also shows the effect of monthly credit (each month's interest earning interest) and the effective annual rate.
- Assumptions shown: a constant daily balance; before tax.

**`deposit_maturity`** (a lump sum, a table of tenure bands):
- The rate of the band that contains the tenure.
- Compounding per year is what the table's annualised-yield column implies (`rate_tables.implied_compounding`), else
  quarterly, and this is stated.
- Whole periods compound; any part-period earns simple interest. This is the same formula the widget's calculator
  uses.

**`recurring_deposit`**: monthly instalments, each compounding quarterly from its deposit month to maturity.

**`periodic_payout`**: `amount × rate / 12` (or `/ 4`), from the payout table when the page has one. A table with
several rate columns (resident, senior citizen) takes `"column"`.

The deterministic FD/RD paths in `rate_overview.py` use the same formulas:
- RD maturity is now computed and stated, not left to the calculator.
- A monthly instalment ("₹10,000 every month") is an RD.
- An amount stated earlier in the conversation carries over to a follow-up that names only a new tenure.

## 6. Response structure by question type

| Question | Answer shape |
| --- | --- |
| "What are the rates / slabs?" | One-line direct answer (range, how it applies) and effective date → complete `table` → conditions |
| "I have ₹X, what will I earn / which rate?" | First sentence gives `{C1.total}` → `calculation` (rows used, steps) → conditions; the table when it helps |
| "Will the whole amount earn X%?" | "No / Yes …" first, why (how slabs apply), then the calculation for the stated amount |
| "Are senior rates different?" | "Yes: … more at each tenure" (worked out row by row) → full table with both columns |
| Savings vs FD | Both calculations for the same amount and period, side by side; liquidity and premature-withdrawal conditions; no recommendation |
| Rate at a tenure / maturity | `rate_highlight` + calculator (deterministic path) |
| Process / documents | Steps / checklist |
| Account action, balance, transfer | Secure-channel card; nothing is done or claimed |

## 7. Routing rules this standard relies on

- A guided journey opens only when the message just states a goal ("I am a senior citizen", "Which account is right
  for me?"). Once the journey's trigger is taken out, if the rest still asks something ("I am an NRI. What deposit
  options…?", "What if I am a senior citizen?"), it is answered.
- Questions told through the customer's situation ("I have ₹11 lakh…", "I am 62…") are always rewritten. The search
  names the products and facts needed, not the personal figures.

## 8. Adding a new kind of table or calculation

- A new table needs no code. Any table whose rows are extracted as `Column: value` sentences is discovered.
- A table whose first column is an amount or tenure range can be used by the existing calculations.
- A new calculation is a function in `calc.py` returning a `Calculation`, one branch in `blocks._run`, and one line
  of the prompt's rule 13.
- Add benchmark cases to `evals/answer_quality/cases.yaml`. Their checks read the reference figures from the index,
  never from the case file.
