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
| Market ranking | Prefers uncertain markets (odds near 50%), judgment pot left, and enough time before the evidence cutoff |
| Primary-source adapters | Read the official record named in the resolution criteria and compute something from it |
| Quality gate (`quality.py`) | Hard-blocks judge-steering text, odds from other markets, opinion, missing sources, more than 3 items. Scores date, figures, primary link, link to the criteria, and shown working. Default pass mark 0.70 |
| Direction required | A candidate must point one way; data that does not lean is held (not worth a slot) |
| Hedge guard | Never submits the opposite side on a market it already has a submission on |
| Dedup | `fact_key` fingerprint + claim similarity against the local ledger and the account's remote submission list |
| Slot policy | At most 2 of the 3 slots per market (configurable), 12 h apart, and never past the cutoff |
| Rate limits | Reads `GET /v1/limits` before each batch, honours `submitsLeftThisHour`, the tier cap, and `retryAfterSeconds`. Never loops on 429 |
| Idempotency | Deterministic `Idempotency-Key` per content, so a retry after a timeout can never use a second slot |

## Adapters (unattended research)

| Adapter | Markets | Evidence it produces |
|---|---|---|
| `pegelonline` | River gauges (e.g. Rhine at Kaub) | 15-day official series: 24 h / 72 h trend, linear and exponential-recession projections vs the threshold |
| `wikipedia` | Article-count thresholds | Required net articles/day vs observed net growth (siteinfo now vs archived Special:Statistics ~30 days ago) |
| `nodejs` | nodejs.org/dist releases | Minor-release cadence from the dist feed + an open release-proposal PR for the target version |
| `github-releases` | GitHub release tags (e.g. oven-sh/bun) | Release gaps, conditional base rate, commits since the last tag |
| `go-release` | go.dev release history | Patch cadence, conditional base rate, golang/go milestone progress |
| `ietf` | IESG ballot markets | Current ballot tally and telechat date from the Datatracker API |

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

Unattended: `nohup ./run.sh loop > logs/nohup.log 2>&1 &` (one instance at a time via `flock`; stops if free disk < 5 GB),
or a cron line `7 * * * * cd /path/delphi-miner && ./run.sh once`.

State: `state/ledger.jsonl` (append-only: submit, result, hold, error, limits records), `logs/`. Both are gitignored.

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
  ledger.py     JSONL log, dedup, hedge guard, report
  agent.py      one cycle: markets -> candidates -> gates -> submit/dry-run -> sync
  cli.py        commands
run.sh          runner (once / loop / check)
queue/          hand-researched candidates (JSON)
```

MIT licence.
