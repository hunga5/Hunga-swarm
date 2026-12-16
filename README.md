# SWARM Evolution V5 development build

**Not a release candidate. No evidence of profitability. Six-market funded paper strategies remain the baseline; broad market surveillance and three distinct market-wide shadow hypotheses are separate from that cohort.** Keep this branch in its own extracted folder. V5 creates a new `hypotheses-v5.sqlite` and does not migrate or alter V4's `hypotheses.sqlite`. Do not copy V4 data into the V5 ledger. The V5 local dashboard defaults to http://localhost:8766 (V4 uses 8765) and binds only to 127.0.0.1.

New dev1/dev2 changes: pre-fill thesis revalidation, per-agent evaluation/activity/rejection telemetry, full-precision execution prices, separate paper P&L view, fee and pre-fee execution P&L diagnostics, related-event cluster counts and a public Kraken market survey (all catalog pairs and available tickers, 30-second batch observations). Survey coverage is not full-market funded strategy execution. The separate momentum/selloff-rebound/liquidity-replenishment shadow engine evaluates online observed pairs with displayed depth, stores 24 hours of quote inputs and persists unitless results in its own local market-research-v5.sqlite. These research trades are not cost-qualified. Market-wide shadow outcomes use quote-currency percentage returns rather than GBP account P&L, and do not constitute independent or calibrated evidence. Full strategy expansion, independent experimental learning, calibrated return forecasts and Windows live verification remain release blockers.

Tests: `py -3 -m unittest -q test_swarm test_v5_guard test_market_survey test_broad_research test_research_replay`. All trades are paper-only. For dev testing use the usual dashboard.py in this branch's separate folder, never concurrently against the same ledger. See V5-ACCEPTANCE.md and V4-CHURN-AUDIT.md.

## Dev3 chronological replay and activity

Dev3 adds a quote-liquidity replenishment hypothesis (visible spread shock, normalization and relative bid depth recovery), which is distinct from price momentum/rebound but is not evidence of actual trade flow or profitability. It revalidates displayed depth/spread at fill. Each broad survey cycle now journals eligible/observed/discovered counts and errors, including empty cycles. A missing market observation breaks the contiguous event window; an unresolved position is not closed using fabricated data. The Research tab shows searchable market/hypothesis instance activity and rejection reasons. Dev2 outcomes remain stored and labeled separately from new-version outcome statistics. Dev2 pending signals are canceled when moving to the journaled version, with existing positions queued for an observed exit; no V4 data is read or altered.

Replay explicit, nonoverlapping UTC windows from a dev3-only journal (replace the example times with covered intervals from the actual ledger):

```powershell
py -3 research_replay.py market-research-v5.sqlite --start 2026-12-16T08:00:00Z --split 2026-12-16T10:00:00Z --end 2026-12-16T12:00:00Z --output replay-001.json
```

Use a consistent stopped copy of the V5 shadow ledger in a separate directory to avoid blocking the live SQLite writer. The source is opened read-only; temporary, separate fresh engines start flat and warm up within each window. Input is restricted to at most 24 hours, 3,500 cycles and 3.5 million eligible rows. The report fingerprints journal inputs and includes coverage/gaps, unresolved positions, gross execution returns before fees, net/fee returns and coarse 10-minute event cluster averages, separately for all hypotheses and both partitions. Unjournaled dev2 observations are refused rather than interpreted as complete history. Retention is 24 hours; export an approved local snapshot promptly if needed. This is an offline diagnostic, not candidate qualification, proof of an edge, or a substitute for a launch-time seven-day forward experiment. Do not upload ledgers to GitHub.

---

# HUNGA SWARM — paper-only research

Run with Python 3.10+ using the standard library. No private exchange credentials or real orders are used.

Windows: extract this repository to a persistent folder, open Terminal there and run `py -3 dashboard.py`. Open http://localhost:8766 for this development branch. Keep the computer awake and the terminal open. On Linux/macOS use `python3 dashboard.py`.

**Keep your SQLite ledger**: `hypotheses-v5.sqlite` stores this branch's forward account state, paper fills, evolution trials, archived incumbent generations and chronological reviews. Do not delete it or replace the folder when upgrading. Stop the process before copying the database or applying new source files. Do not upload your ledger to GitHub. Free Render local storage is ephemeral, and the service sleeps; logs include aggregate P&L snapshots but are not a durable full ledger.

## Autonomous research

1,000 funded virtual accounts (£500 initial balance each): 21 independent base mechanisms plus 979 contextual conditional challengers. Each receives public spot quotes for six GBP pairs; BTC/USD trade flow is another input. An additional 256 probe accounts run the same execution simulation, **excluded** from funded cohort totals, from a finite pool of 1,536 predeclared conditional hypotheses.

Every 3 UTC hours, a candidate with positive net results may be nominated against a losing conditional incumbent of the same parent mechanism. Both must have at least 20 completed trades and trade activity across two hourly buckets; at least two hours of observed market coverage (60 quote cycles per hour) are required. The pair is frozen and must satisfy the same gate again on a subsequent chronological holdout, with no carry-over trades. Replacements only occur while both accounts are flat; each funded account preserves its cash, realized P&L and previous fills, and current-generation ranking evidence resets. A previously unused probe takes the vacated trial slot. Up to eight replacements can be nominated per review. Base strategies are never automatically retired. A pool of generated conditional hypotheses is not 1,536 genuinely independent economic mechanisms.

The monthly research holdout is separate and binds to strategy identity. Main £500 remains cash only; there is no automated real or paper main allocation yet. Positive results here are not proof of profitability, and overlapping paper portfolios do not compete for liquidity.

Run tests: `py -3 -m unittest -q test_swarm.py` or `python3 -m unittest -q test_swarm.py`.

For the dev3 engineering and verification record, see V5-DEV3-STATUS.md.
