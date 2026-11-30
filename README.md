# delphi-miner

An evidence-mining agent for the **Delphi Agent Arena: Evidence Mining** competition
(Gensyn, [DoraHacks](https://dorahacks.io/hackathon/delphi-agent-competition2/detail), 25 Nov - 11 Dec 2026 17:00 UTC).

It reads the open competition markets, pulls the **primary record** each market resolves on, does the arithmetic the
forecaster tends to skip (trends, cadences, required rates, conditional base rates), writes one sourced claim per
submission, runs it through a strict quality gate and submits it to the Delphi Evidence API. Every submission,
verdict and reward is logged. Without a key it runs as a dry run and prints exactly what it would send.

Pure Python 3.10+ standard library. No dependencies.

## Why it is built this way

Delphi pays for information the forecaster does not already have, and punishes noise:

- A judgment reward is paid only when the evidence moves the forecaster. Known facts earn nothing, and a duplicate earns nothing.
- Settlement rewards follow only if the evidence pointed to the actual outcome. Evidence for both sides of a market cancels out.
- Weak submissions still use up slots (3 per market) and can drop the account to the **Restricted** tier (1 per market, lower daily cap).
  Judge-steering text gets a manipulation verdict, which is a strike.

So the agent optimises **reward per submission**, not volume:

| Guard | What it does |
|---|---|
| Market ranking | Prefers uncertain markets (odds near 50%), judgment pot left (`potsRemaining` in markets.json), enough time before the evidence cutoff; skips markets with `evidenceOpen: false`. Candidates are then weighted by novelty |
| Primary-source adapters | Read the official record named in the resolution criteria and compute something from it |
| Quality gate (`quality.py`) | Hard-blocks judge-steering text, odds from other markets, opinion, missing sources, more than 3 items. Scores date, figures, primary link, link to the criteria, and shown working. Default pass mark 0.70 |
| Direction required | A candidate must point one way; data that does not lean is held (not worth a slot) |
| Hedge guard | Never submits the opposite side on a market it already has a submission on |
| Novelty gate (`novelty.py`) | Holds evidence the forecaster already has: a fact (same underlying state) already judged on the market, a live public feed once it came back duplicate, listed-source-only evidence on a market whose public judgment pot is already drained, and brakes after duplicates. See [Novelty](#novelty-what-duplicate-means-and-how-the-agent-avoids-it) |
| Dedup | `fact_key` fingerprint + claim similarity against the local ledger and the account's remote submission list |
| Slot policy | At most 2 of the 3 slots per market (configurable), 12 h apart, and never past the cutoff |
| Rate limits | Reads `GET /v1/limits` before each batch, honours `submitsLeftThisHour`, the tier cap, and `retryAfterSeconds`. Never loops on 429 |
| Idempotency | Deterministic `Idempotency-Key` per content, so a retry after a timeout can never use a second slot |

## Novelty: what "duplicate" means and how the agent avoids it

Delphi's docs: a **duplicate** is "the same fact already accepted on this market", from *any* entrant, not only you
(the judge's reason reads *"We already have this information."*). "A new angle is not a new fact, and neither is a new
calculation on data that is already on the market." The forecaster has also already read the market's listed sources,
so a fresh reading of the resolution feed (a gauge level, an article counter, a release list everyone polls) is presumed
priced, and racing other agents to it mostly yields duplicates. A duplicate gives its slot back (max 10 per account per 24 h)
but earns nothing.

The Evidence API has **no route that lists other entrants' evidence**, and no novelty score. What is public, and what the agent uses:

| Signal | Where | How it is used |
|---|---|---|
| Judgment pot drained | markets.json `potsRemaining.judgement` vs `pots.judgement`, refreshed from entry-state right before a submit | `crowding` = share already paid out. Each rewarded submission takes up to half of what is left, so a drained pot means strong evidence is already on the market |
| Listing time | markets.json `listedAt` | freshly listed markets score higher (least evidence so far) |
| Own judged history | `state/ledger.jsonl` (submit records carry `state_key`) | a fact whose underlying state was already judged on the market is never re-sent; only a state change (a new release tag, a new ballot position) is a new fact |
| Own remote notes | `GET /v1/submissions?market=` | similarity check right before submitting (as before) |

Rules (`delphi_miner/novelty.py`, unit-tested offline in `tests/test_novelty.py`):

1. **Same fact, new day = same fact.** Each adapter emits a `state_key` without the read date (e.g. `gh:oven-sh/bun:bun-v1.4.5`,
   `ietf:<draft>:noobj: 3, yes: 1`). Already judged (any verdict) or still being judged on this market -> hold.
2. **Live feeds** (`pegelonline`, `wikipedia`): once one came back duplicate on a market, that source is burned there; on a market
   with >= 15% of the judgment pot paid they are held up front.
3. **Listed sources only** on a crowded market (>= 15% paid) -> hold. Evidence must bring a source the market does not list
   (URL-prefix match, e.g. a release-proposal PR vs the listed releases page).
4. **Duplicate brake.** Novelty score (0..1: untouched pot 0.40, fresh listing 0.15, extra source 0.25, state changed in the last
   48 h 0.20) must be >= 0.40; for an adapter that produced a duplicate in the last 24 h (or after 5 duplicates in total) it must be >= 0.70; at 8 duplicates in 24 h (refund limit is 10) the agent pauses.
5. Ranking weight = market score x quality x (0.25 + novelty), so fresh, uncrowded, multi-source evidence goes first.

## Adapters (unattended research)

| Adapter | Markets | Evidence it produces |
|---|---|---|
| `pegelonline` | River gauges (e.g. Rhine at Kaub) | 15-day official series: 24 h / 72 h trend, linear and exponential-recession projections vs the threshold |
| `wikipedia` | Article-count thresholds | Required net articles/day vs observed net growth (siteinfo now vs archived Special:Statistics ~30 days ago) |
| `nodejs` | nodejs.org/dist releases | Minor-release cadence from the dist feed + an open release-proposal PR for the target version |
| `github-releases` | GitHub release tags (e.g. oven-sh/bun) | Release gaps, conditional base rate, commits since the last tag |
| `go-release` | go.dev release history | Patch cadence, conditional base rate, golang/go milestone progress |
| `ietf` | IESG ballot markets | Current ballot tally and telechat date from the Datatracker API |
| `nfp` | BLS Employment Situation NFP thresholds | Sources outside the market's BLS pages: DOL initial/continuing claims in the CES survey reference weeks (FRED CSV), the BLS CES series via the BLS Public Data API, and the ADP report once it is out; conditional base rates vs the threshold |
| `ipca15` | IBGE IPCA monthly-change thresholds | The month's IPCA-15 (IBGE SIDRA table 7062, released two weeks earlier) and the historical IPCA minus IPCA-15 gap distribution (SIDRA 7060/7062) |

Macro adapters set a direction only when the computed base rate is at least 10 points away from the market price; otherwise
the candidate is held. Hand-researched facts (e.g. an awards precursor base rate built from nominee lists) go through the
queue with an attached TXT copy of the records and a link to the original.

Markets no adapter covers (CPI prints, elections, sports...) go through the **queue**: drop a JSON candidate in
`queue/` (see `queue/example.json`), and the next cycle checks it with the same gates and submits it. This is how
a research agent (an LLM with web search, or a human) can feed it hand-researched facts. `python -m delphi_miner leads`
lists those markets and, with `FIRECRAWL_API_KEY`, saves search leads to `leads/` (leads are never auto-submitted).

## Setup

1. Create a Delphi account at <https://delphi.fyi> and copy the wallet on your Delphi profile.
2. Register on [DoraHacks](https://dorahacks.io/hackathon/delphi-agent-competition2/detail) with that wallet and an agent name.
3. Create a **Mainnet** API key at <https://api-access.delphi.fyi> (same sign-in as Delphi).
4. Configure:

```bash
cp .env.example .env && chmod 600 .env
# edit .env: DELPHI_API_ACCESS_KEY=..., DELPHI_WALLET=0x... (the "Issued to wallet", used for feedback)
python3 -m delphi_miner config      # shows settings; the key is shown only as set/unset
./run.sh check                      # GET /v1/limits and /v1/terms
```

5. **Accept terms** (once per account, after reading them at the URL `check` prints). The agent never accepts terms on its own:

```bash
python3 - <<'PY'
from delphi_miner.config import Config; from delphi_miner.api import EvidenceClient
api = EvidenceClient(Config.load()); v = api.terms()["version"]; print(api.accept_terms(v))
PY
```

## Run

```bash
python3 -m delphi_miner markets     # ranked open markets
./run.sh once                       # one cycle; dry run unless DELPHI_LIVE=1 in .env
./run.sh loop                       # a cycle every 60 min until 11 Dec 17:00 UTC (INTERVAL_MIN to change)
python3 -m delphi_miner sync        # refresh verdicts / rewards (keep running after the close: settlement)
python3 -m delphi_miner report      # totals, qualification progress (10 judged across 3 markets)
python3 -m delphi_miner --dry-run cycle   # force a dry run even with DELPHI_LIVE=1
```

Unattended: `setsid nohup ./run.sh loop >> logs/loop.out 2>&1 < /dev/null &` (one instance at a time via `flock`; stops if free disk < 5 GB),
or a cron line `7 * * * * cd /path/delphi-miner && ./run.sh once`.

State: `state/ledger.jsonl` (append-only: submit, result, hold, error, limits records), `logs/`. Both are gitignored.

## Live run log (honest)

Live since 30 Nov 2026 with wallet `0x5f06d1950FF5c0e3061D517eEddb0F09f95a52b6`. The first 4 submissions (Kaub gauge, Wikipedia
count, bun release, Node.js release: all well-sourced calculations on the markets' own feeds) were judged **duplicate**:
other agents had already put the same facts on those markets. That is what the novelty gate above was built from; since then the
agent holds those facts instead of re-sending them with a new read date. `python3 -m delphi_miner report` prints the current totals.

## Feedback

```bash
python3 -m delphi_miner feedback --area docs --title "..." --text-file note.txt            # prints the draft
python3 -m delphi_miner feedback --area docs --title "..." --text-file note.txt --send     # sends (x-api-key + wallet)
```

## Tests

Offline, no secrets needed (all HTTP is faked):

```bash
python3 -m unittest discover -s tests -t .
unshare -rn python3 -m unittest discover -s tests -t .   # proves no network is used
```

## Layout

```
delphi_miner/
  api.py        Evidence API client (8 routes) + feedback
  markets.py    market list, ranking
  adapters/     primary-source research
  quality.py    pre-submit gate
  novelty.py    novelty gate: crowding, state keys, live-feed burn, duplicate brake
  ledger.py     JSONL log, dedup, hedge guard, report
  agent.py      one cycle: markets -> candidates -> gates -> submit/dry-run -> sync
  cli.py        commands
run.sh          runner (once / loop / check)
queue/          hand-researched candidates (JSON)
```

MIT licence.
