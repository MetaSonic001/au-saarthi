# Cost per interaction: measured tokens × published prices

Sections 1 onwards were written before a paid model was used, so their costs are **measured token usage × each provider's published price**.
Prices change often: re-check the provider pages below before quoting a number, and re-run
`saarthi eval --api … --judge` on the sandbox model to replace estimates with measurements (the API logs
`cost_usd` and `tokens` for every answer).

## 0. The current build

**Measured on 30 December 2026** (one answer flow, `gpt-6-luna`, 458 answers written by the model on a laptop): **$0.0005 an answer on average**,
$0.0016 at most. Typical wait 2.8 s, 95% within 5.3 s; on the live site 3.3 s and 8.1 s. Test questions follow each other closely, so the
provider's discount for repeated input applied more often than it will with customers: **plan with about $0.001**, or $100 for 100,000 answers.
Plain rates and simple sums come from AU's tables and cost nothing. The rows below are from the flow before it.

The advisor reads fact sheets and more of AU's own text, and can use tools, so an answer now takes more input than the first
version did (sections 1 to 3 below, kept for the record). Averages over test answers in English, Hindi, Hinglish, Marathi and Tamil:

| Models | Answers | Input / output tokens per answer | Cost per answer | Typical wait | Slowest 5% |
| --- | --- | --- | --- | --- | --- |
| `gpt-6-luna` answers, `gpt-5.4-mini` reads the question | 31 | 26,265 / 473 | $0.0032 | 7.2 s | 14.9 s |
| `gpt-6-luna` for both (**now the default**) | 50 | 22,776 / 503 | $0.0010 | 7.2 s | 12.3 s |

One small model for both jobs costs about a third as much at the same speed, and we saw no loss of quality on these questions. The set is
small: the full test run decides. About 1,000 answered questions cost about $1 and 100,000 about $100. Questions that need no model
(blocked card, attacks, off-topic) add nothing. Much of the input is the same on every
question, and the provider charges a tenth of the price for that part. Prices are the ones set in `config.py`: check them before quoting.

## 1. Measured token usage (Groq, `openai/gpt-oss-120b` + `gpt-oss-20b`)

From the 160 logged questions that reached the LLM (`interactions` table; understand + answer calls summed):

| Per answered question | Mean | Median | 90th percentile |
| --- | --- | --- | --- |
| Input (prompt) tokens | 3,259 | 3,042 | 5,260 |
| Output tokens (includes reasoning) | 235 | — | 400 |
| Measured cost on Groq | $0.00053 | | |

Not every question reaches the LLM. Secure-channel requests (lost card, fraud), attacks, out-of-scope questions,
"not found" (weak evidence) and cache hits are answered without it. In our test logs that was a third to a half of
questions, but tests over-sample attacks and edge cases; real traffic is mostly information questions, so the
estimates below assume **70% of questions call the LLM**.

## 2. Formula

```
LLM cost per question = 0.70 × (input_tokens × input_price + output_tokens × output_price) / 1,000,000
```

## 3. Estimates by model (mean tokens: 3,259 in / 235 out)

Prices are USD per 1M tokens (input / output), standard on-demand, from the sources listed in section 6. "Per
answer" = one LLM-answered question; "per 1k questions" applies the 70% rate.

| Provider / model | Price in / out | Per answer | Per 1k questions | 100k questions / month | 1M / month |
| --- | --- | --- | --- | --- | --- |
| Groq `gpt-oss-120b` (what we tested) | 0.15 / 0.60 | $0.00063 | $0.44 | $44 | $440 |
| Groq `gpt-oss-20b` (fallback) | 0.075 / 0.30 | $0.00032 | $0.22 | $22 | $220 |
| OpenAI GPT-5 mini | 0.25 / 2.00 | $0.00128 | $0.90 | $90 | $900 |
| OpenAI GPT-5 nano | 0.05 / 0.40 | $0.00026 | $0.18 | $18 | $180 |
| OpenAI GPT-4.1 mini | 0.40 / 1.60 | $0.00168 | $1.18 | $118 | $1,180 |
| Amazon Bedrock Nova Micro (us-east-1 list) | 0.035 / 0.14 | $0.00015 | $0.10 | $10 | $100 |

Caveats:

* **Lifecycle:** some sources list GPT-5 mini/nano and GPT-4.1 mini as deprecated or shut down in December 2026, and
  newer models replace them. Use the models the sandbox actually offers and plug their prices into the formula.
* **Reasoning tokens:** reasoning models bill hidden reasoning as output. Our 235-token average uses low reasoning
  effort; at medium effort output can double, so the output-heavy prices (GPT-5 mini) rise most.
* **Tokenisers:** gpt-oss uses the same tokeniser family as current OpenAI models, so counts carry over almost exactly.
  Bedrock models (Nova, Llama, others) tokenise differently; Hindi in Devanagari can take noticeably more tokens.
  Re-measure on a 50-question Hindi/Hinglish sample before relying on a Bedrock estimate.
* **Region:** Bedrock prices in ap-south-1 (Mumbai) can be higher than the us-east-1 list price; check the pricing
  page with Mumbai selected.
* **Prompt caching:** our system prompt and rules are the same on every call. Providers that cache repeated prompt
  prefixes (Groq, OpenAI, Bedrock) charge about half or less for those tokens, cutting input cost by roughly 20–40%.

## 4. Voice

Speech to text with Whisper `large-v3-turbo` on Groq is billed per audio hour (about $0.04/hour at the time of
writing): a 15-second question costs about $0.0002. Spoken replies use the browser's own voices: $0.

## 5. Total cost per interaction (infrastructure + LLM)

Infrastructure is mostly fixed (see EXPLAINER §7): about **$200–230/month** for a dev/test environment and
**$480–700/month** for production. The share per question falls with volume:

| Questions / month | Infra per question (prod) | LLM per question (gpt-oss-120b) | Total per question |
| --- | --- | --- | --- |
| 10,000 | $0.048–0.070 | $0.00044 | ≈ $0.05–0.07 |
| 100,000 | $0.0048–0.0070 | $0.00044 | ≈ $0.005–0.007 |
| 1,000,000 | $0.0005–0.0007 + more API tasks | $0.00044 | ≈ $0.001–0.002 |

At low volume the fixed infrastructure dominates; at AU's real traffic the LLM and API tasks dominate. The admin
console shows the measured cost per answer from the logs.

## 6. Sources (check before quoting)

* Groq pricing for gpt-oss-120b ($0.15 / $0.60): https://llmcostlab.com/news/gpt-oss-120b-groq-pricing/ ,
  https://plugsky.com/articles/groq-pricing (official: https://groq.com/pricing)
* OpenAI model prices: https://www.calcis.dev/pricing/openai , https://api.foo/docs/en/openai-api-pricing/
  (official: https://platform.openai.com/docs/pricing)
* Amazon Bedrock: https://aws.amazon.com/bedrock/pricing/ (select Asia Pacific (Mumbai)),
  https://www.cloudzero.com/blog/amazon-bedrock-pricing/
