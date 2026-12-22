# Token usage, last 30 days, priced at API rates (2026-12-19)

The question: what would the last month of Claude usage tracked by wpk cost at
API rates on Anthropic, OpenAI and Amazon?

**Short answer:** **about $5,700 on Anthropic's API**. It would cost the same on
Amazon Bedrock's global endpoints and about $6,250 on Bedrock's regional
endpoints. On OpenAI, priced at the closest model tiers, it would cost
**$3,500 to $12,800**. Where it lands depends mostly on whether Opus 5.5's work
would run on GPT-6.2 Sol or GPT-6.3 Astra. Amazon's own Nova models range from
$900 to $13,000, but they aren't a like-for-like substitute for this workload.
Amazon's newest model, **Ergo 1.0** (an open-weight model for coding and agents),
would cost **about $890**, roughly one-sixth of Anthropic's price. That assumes
it does the work in the same tokens, which hasn't been tested.

## 1. Data and method

- Source: the wpk token ledger (`wpk usage`, `$WPK_HOME/usage/ledger.db`). It
  holds per-reply usage from every Claude transcript on this machine, bucketed
  hourly. I ran `wpk usage collect` first. The window is 2026-11-19 to
  2026-12-19 (30 days).
- Each model's tokens were split into uncached input, 5-minute cache writes,
  1-hour cache writes, cache reads and output, then priced against each
  provider's list prices. Script:
  `/tmp/claude-1000/s/701657503817/scratchpad/price.py` (copy it into the repo
  if you want to keep it).
- OpenAI charges long-context rates when a request's prompt is over 272K
  tokens. The hourly ledger can't show request size, so I scanned the
  transcripts (117,048 replies). **12.4% of prompt tokens and 2.9% of output
  tokens** came from requests over 272K. Those shares were priced at OpenAI's
  long rates.
- Excluded: `muse-glimmer-1.5` (206K tokens, an unknown provider).

## 2. What was used

| Model | Uncached input | Cache write 5m | Cache write 1h | Cache read | Output |
|---|---:|---:|---:|---:|---:|
| claude-opus-5-5 | 0.23M | 79.2M | 188.3M | 9,146.7M | 76.8M |
| claude-fable-5-1 | 0.05M | 5.1M | 4.0M | 177.9M | 2.5M |
| claude-sonnet-5 | 0.00M | 1.2M | 2.5M | 175.1M | 1.1M |
| claude-fable-5-2 | 0.00M | 0.1M | 0.5M | 19.9M | 0.2M |
| claude-haiku-4-5 | 0.01M | 0.1M | 4.6M | 4.8M | 1.3M |
| claude-sonnet-5-5 | 0.00M | 0.2M | 0.8M | 2.2M | 0.1M |
| claude-haiku-5-5 | 0.00M | 0.7M | 0 | 0.6M | 0.1M |
| **Total** | **0.35M** | **86.5M** | **200.8M** | **9,527M** | **82.1M** |

About **9.9B tokens**, of which **96% are cache reads**. Opus 5.5 accounts for
96% of tokens and 93% of cost.

By source (wpk's estimate): interactive sessions **$3,278** (319 sessions),
runner steps **$2,399** (2,113 sessions), wpk's own model calls $26, console
$0.40. The average is about $190/day. The highest day was 2026-11-29 at $397.

## 3. Cost by provider

### Anthropic (first-party API, list prices)

| Model | Cache writes | Cache reads | Output | Total |
|---|---:|---:|---:|---:|
| Opus 5.5 ($4 / $20; read $0.20; write $5 at 5m, $8 at 1h) | $1,902 | $1,829 | $1,535 | **$5,268** |
| Fable 5.1 | $144 | $44 | $126 | $315 |
| Sonnet 5 | $13 | $35 | $11 | $59 |
| Fable 5.2 | $9 | $4 | $7 | $20 |
| Haiku 4.5, Sonnet 5.5, Haiku 5.5 | | | | $21 |
| **Total** | | | | **$5,684** |

The cost is split roughly evenly three ways: cache writes 36%, cache reads 34%,
output 30%. Uncached input costs about $1. **The 1-hour cache writes on Opus
alone cost $1,506**, the largest single line item.

### Amazon

AWS price list API, us-east-1, read today:

| Option | 30-day cost | Notes |
|---|---:|---|
| Claude on Bedrock, global endpoint | **$5,684** | Same per-token prices as Anthropic for every model used |
| Claude on Bedrock, regional endpoint | **$6,252** | +10% on every token category |
| **Ergo 1.0 for everything, global** | **$891** | Launched 2026-12-01: open-weight model for coding and agents, 1.1T parameters (MoE, 55B active), 1M context. $1 in, $0.03 cache read, $1.25 cache write (only a 30-minute write is listed, so both write lifetimes were priced at it), $3 out. Split: writes $359, reads $286, output $246 |
| Ergo 1.0, regional | $981 | +10% |
| Nova 2 Lite for everything | $920 | $0.30 in, $0.075 cache read, free cache writes, $2.50 out. A much smaller model |
| Nova 2 Pro (preview) for everything | $4,158–$13,089 | $1.25 / $10. **No cache-read price is listed.** Billed as full input, the 9.5B cache reads dominate. $4.2k assumes Lite's 75% cache discount |
| Nova Premier for everything | $7,700 | $2.50 in, $0.625 cache read, $12.50 out |

If "Amazon" means running these same Claude models, Bedrock global costs the
same as Anthropic. Regional endpoints cost 10% more. Moving to Nova means a
different model. The cost then depends almost entirely on how Nova prices cache
hits, because this workload is 96% cache reads.

### OpenAI

developers.openai.com pricing, standard tier. GPT-6 models charge separately
for 30-minute and 12-hour cache writes. I mapped Anthropic's 5-minute writes to
30-minute writes and 1-hour writes to 12-hour writes.

| Scenario | 30-day cost |
|---|---:|
| Everything on GPT-6.2 Sol ($2 / $10; read $0.10; write $2.50 at 30m, $5 at 12h) | **$3,276** |
| Tier-matched, Opus→Sol (Fable→6.3 Astra, Sonnet→Sol, Haiku→6.1 Terra) | **$3,523** |
| Everything on GPT-5.5 ($5 / $30; read $0.50; no write charge) | $9,469 |
| Everything on GPT-5.6 Sol ($5 / $30; read $0.50) | $11,283 |
| Tier-matched, Opus→Astra | **$12,788** |
| Everything on GPT-6.3 Astra ($8 / $40; read $0.40; write $10 at 30m, $20 at 12h) | $13,102 |
| Everything on GPT-6.1 Terra ($1 / $5) | $1,638 |

The tiers matched on price alone: GPT-6.3 Astra costs the same as Fable 5.2
($8 / $40), and GPT-6.2 Sol costs the same as Sonnet 5.5 ($2 / $10). Opus 5.5
($4 / $20) sits between them, so the honest OpenAI estimate is a range. I have
not measured whether Sol or Astra matches Opus 5.5 on your work.

Astra costs more than twice as much as Opus 5.5 for this workload for two
reasons. Its cache reads cost twice as much ($0.40 vs $0.20). Its 12-hour cache
writes cost 2.5x Opus's 1-hour writes ($20 vs $8). If 1-hour writes mapped to
Astra's 30-minute writes instead, the all-Astra figure falls by about $2,000 to
about $11,100.

### Meta Muse Glimmer 1.5 (OpenRouter)

`meta/muse-glimmer-1.5` was listed on OpenRouter on 2026-12-18. It has a 1M
context. Per million tokens: $0.30 in, $0.04 cache read, $1.20 out. No
cache-write price is listed, so writes were priced as input. Prices come from
OpenRouter's models API (`/api/v1/models`), read 2026-12-19.

| Scenario | 30-day cost |
|---|---:|
| Everything on Glimmer 1.5 | **$566**: writes $86, reads $381, output $98 |

That is about one-tenth of Anthropic's figure. Glimmer is Meta's small tier:
the earlier Glimmer 30B was distilled from Muse Spark for running on consumer
hardware. Meta's top tier, Muse Wonder, is priced like Opus 5.5 ($4 / $20, read
$0.20), so read the Glimmer figure as a lower bound, not a like-for-like
substitute. The ledger
already contains 2 sessions on `muse-glimmer-1.5` (206K tokens). They show as
unpriced; at these rates they cost about $0.03.

## 4. Caveats

1. **Tokenizers differ.** Claude 4.7 and later models use a tokenizer that
   produces about 30% more tokens than earlier Claude models for the same text.
   OpenAI's and Amazon's tokenizers count differently again. If they produce
   fewer tokens for the same text, which is plausible but unmeasured here, the
   OpenAI and Nova figures above are too high, by up to about 20–25%.
2. **Behaviour isn't constant.** Another model would produce different output
   lengths, turn counts and cache hit rates on the same work. Its longer cache
   lifetimes (30 minutes, 12 hours) might also need fewer writes. These figures
   show what *these exact tokens* would cost, not what *this work* would cost.
3. **Coverage is this machine only.** Sessions on other machines, and sessions
   whose transcripts were deleted, aren't counted. The transcript scan found
   about 3% less than the ledger, so a few transcripts are already gone.
4. **List prices only.** No volume discounts, Batch pricing or Flex pricing.
   Batch doesn't apply to interactive agent loops anyway.
5. If you're on a Claude subscription, this is a notional API-equivalent figure,
   not what you were charged.

## 5. Problems found in wpk's own figures

- `src/work_packet/prices.toml` has no entries for `claude-fable-5-2`,
  `claude-sonnet-5-5` or `claude-haiku-5-5`, so wildcard entries for other
  models price them:
  - `claude-fable-5-2` matches `claude-fable-5*` and gets Fable 5 prices
    ($10 / $50, cache read $1.00). The correct prices are $8 / $40 and $0.20.
    wpk shows $40.12; the correct figure is $20.16.
  - `claude-sonnet-5-5` matches `claude-sonnet-5*` and gets cache reads at
    $0.20. The correct price is $0.10.
  - `claude-haiku-5-5` matches nothing and shows as unpriced (`*`).
- In `wpk usage`, the `tokens` and `work tokens` columns (`cli.py` `cmd_usage`,
  `sum(u.values())`) count `cache_creation_1h_input_tokens` twice, because it
  is a subset of `cache_creation_input_tokens`. Over the 30 days that adds
  about 200M tokens: 10.10B shown against about 9.90B actual. Dollar figures
  are unaffected, because `cost.session_usd` handles the subset correctly.

## Sources

- Anthropic pricing: https://platform.claude.com/docs/en/about-claude/pricing
- OpenAI pricing: https://developers.openai.com/api/docs/pricing
- AWS price list API (offers `AmazonBedrockFoundationModels`, `AmazonBedrock`,
  us-east-1): https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/index.json
- Bedrock pricing page: https://aws.amazon.com/bedrock/pricing/
