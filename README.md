# HUNGA SWARM · Adaptive perpetual research preview

[Current installation, checks and limits](OVERHAUL.md). Paper only. The older build notes below describe previous versions and are retained for historical reference.

---

# SWARM Evolution V5 development build

**Dev4 is a development build, not a release candidate. It expands compatible funded paper execution beyond the original six markets. No evidence of profitability.** Keep this branch in its own extracted folder. Dev4 creates a new `hypotheses-v5-wide.sqlite` and does not overwrite Dev3's `hypotheses-v5.sqlite` and does not migrate or alter V4's `hypotheses.sqlite`. Do not copy V4 or Dev3 data into the wide ledger. The V5 local dashboard defaults to http://localhost:8766 (V4 uses 8765) and binds only to 127.0.0.1.

New dev1/dev2 changes: pre-fill thesis revalidation, per-agent evaluation/activity/rejection telemetry, full-precision execution prices, separate paper P&L view, fee and pre-fee execution P&L diagnostics, related-event cluster counts and a public Kraken market survey (all catalog pairs and available tickers, 30-second batch observations). Survey coverage is not full-market funded strategy execution. The separate momentum/selloff-rebound/liquidity-replenishment shadow engine evaluates online observed pairs with displayed depth, stores 24 hours of quote inputs and persists unitless results in its own local market-research-v5.sqlite. These research trades are not cost-qualified. Market-wide shadow outcomes use quote-currency percentage returns rather than GBP account P&L, and do not constitute independent or calibrated evidence. Full strategy expansion, independent experimental learning, calibrated return forecasts and Windows live verification remain release blockers.

Tests: `py -3 -m unittest -q test_swarm test_v5_guard test_market_survey test_broad_research test_research_replay test_wide_markets`. All trades are paper-only. For dev testing use the usual dashboard.py in this branch's separate folder, never concurrently against the same ledger. See V5-ACCEPTANCE.md and V4-CHURN-AUDIT.md.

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

**Keep your SQLite ledger**: `hypotheses-v5-wide.sqlite` stores this branch's forward account state, paper fills, evolution trials, archived incumbent generations and chronological reviews. Do not delete it or replace the folder when upgrading. Stop the process before copying the database or applying new source files. Do not upload your ledger to GitHub. Free Render local storage is ephemeral, and the service sleeps; logs include aggregate P&L snapshots but are not a durable full ledger.

## Autonomous research

1,000 funded virtual accounts (£500 initial balance each): 21 independent base mechanisms plus 979 contextual conditional challengers. Each receives public spot quotes for six GBP pairs; BTC/USD trade flow is another input. An additional 256 probe accounts run the same execution simulation, **excluded** from funded cohort totals, from a finite pool of 1,536 predeclared conditional hypotheses.

Every 3 UTC hours, a candidate with positive net results may be nominated against a losing conditional incumbent of the same parent mechanism. Both must have at least 20 completed trades and trade activity across two hourly buckets; at least two hours of observed market coverage (60 quote cycles per hour) are required. The pair is frozen and must satisfy the same gate again on a subsequent chronological holdout, with no carry-over trades. Replacements only occur while both accounts are flat; each funded account preserves its cash, realized P&L and previous fills, and current-generation ranking evidence resets. A previously unused probe takes the vacated trial slot. Up to eight replacements can be nominated per review. Base strategies are never automatically retired. A pool of generated conditional hypotheses is not 1,536 genuinely independent economic mechanisms.

The monthly research holdout is separate and binds to strategy identity. Main £500 remains cash only; there is no automated real or paper main allocation yet. Positive results here are not proof of profitability, and overlapping paper portfolios do not compete for liquidity.

Run tests: `py -3 -m unittest -q test_swarm.py` or `python3 -m unittest -q test_swarm.py`.

For the dev3 engineering and verification record, see V5-DEV3-STATUS.md.

## Dev4: funded wide-market execution

The 201 funded and 20 probe programs whose base hypotheses and conditions require only their own market's quotes may choose from the shared 30-second Kraken survey. Other programs still use their original six fast GBP markets and BTC/USD execution input; they are not silently retargeted. All eligible pairs are scanned for portable base events; each portable account evaluates at most one market per new snapshot, choosing an available matching hypothesis or rotating through eligible assets. A position or pending entry remains bound to its original pair. Shared parent/asset cooldown (five minutes) and one outstanding entry per parent/asset within a cohort prevent duplicate clones; continued signals may trigger again after cooldown. Probe and funded claims are separate. No increased trade quota.

Select one online GBP, USD or EUR pair per asset (GBP first) with valid observed bid, ask and displayed sizes. Convert non-GBP to GBP using the same survey's actual GBP cross bid/ask and displayed depth; reject missing conversion and unsupported quote currencies. The simulator assumes 0.4% fee / 0.03% extra slippage per leg, two legs for non-GBP; FX effects are modeled, not live orders. Market prices and trade accounting are GBP-equivalent. Retain original pair for exits even if a preferred pair changes. A missing/stale quote cancels pending entry and queues a fresh-observation exit, marking open positions at their last known bid and flagging stale valuation. Never fabricate fills. Conversion context is stored in the SQLite closed-fill audit table. Funded wide evaluations, actual entries and closed fills per pair are shown under Markets, distinct from survey coverage.

The wider execution cadence and market-routing selection create a new strategy experiment. Automatic promotions are deliberately paused on the expanded ledger until matched-market, chronological holdout methodology is implemented. Monthly research status remains non-qualified; no main portfolio allocation. Dev3 and V4 ledgers are unchanged. Run the branch in a separate folder on localhost:8766 after stopping a previous instance on that port. No Render deployment.

## Dev5: opportunity diagnostics and cost-screen experiment

The local launch now uses a separate `hypotheses-v5-cost.sqlite` ledger. Dev4's ledger remains unchanged. Cluster analytics group closed funded fills in a rolling 24-hour window by parent, canonical asset, direction and 30-second opened bucket, plus a cross-parent view. Equal-weight cluster means are descriptive; time bucketing and market correlation limit independence. Cash baseline is zero; matched random/buy-hold baselines are not implemented.

Funded cold-start exploration uses a 1.2% modeled break-even mid-price move budget; non-GBP pairs typically exceed it under the existing doubled-fee assumption. Probes are exempt from this new gate but retain normal size, spread, signal and cooldown controls. Once 20 distinct asset/time clusters span two hours in the previous 24h, a parent/cadence/fee group uses the mean realized gross midquote move minus one standard-error heuristic; the estimate must exceed modeled current break-even plus 0.15 percentage points. Observations are persisted at exit, and only previously closed observations train the heuristic. This is not an independently validated forecast. No fixed assumed edge and no retrospective recreation of missing midpoint data. Promotions and main allocation remain paused. Trade feed diagnostics expose poll counts, duplicate/old/future rows, cursor and receipt timestamps.

Tests use synthetic inputs, no live orders. Start Dev5 in a new folder with Dev4 stopped if sharing port 8766; no balance/history transfer. 

## Dev6: isolated probe learning (separate experiment)

Dev6 launches on a new `hypotheses-v5-probe.sqlite` ledger; no Dev5 history is reclassified or imported. All 1,000 funded accounts initially stay in cash while 256 probe accounts collect simulated observations. Predeclared round-robin allocation across available parent/cadence groups increases portable probes from 20 to 54. This is static balancing, not an adaptive exploration scheduler or a new economic mechanism registry.

Only actual closed probe observations train the new estimator. Observe gross midpoint return, net notional return and the signal-time cost estimate. Training uses up to 7 days of past observations, grouped by parent/cadence/fee rate and equal-weight canonical asset/5-minute signal clusters; at least 30 clusters spanning six hours. Freeze forecasts at actual review receipt in three-hour windows, with no retrospective forecasts when offline. The estimate is mean gross midpoint return minus one standard-error heuristic, not an independence-adjusted interval.

Review only observations signalled and opened after the freeze and closed before the window ends. Each group must have at least 15 test clusters and 10 predicted cost-clearing clusters, both spanning at least an hour. Require better mean absolute gross-return error than a zero forecast and positive mean actual net return among the selected clusters, in two consecutive completed windows. A new funded entry also must clear its current modeled cost plus the margin. A late snapshot predating the forecast cannot use it. Missing or failed windows revoke eligibility. This gate authorizes group-level research only; it is not validation of each conditional strategy, and probe signals themselves remain selection-biased.

Zero-return prediction and cash are explicit baselines; matched random and passive buy/hold trading benchmarks are not implemented. Main allocation and promotions remain paused. No claim of profitability. The conservative startup may leave funded accounts inactive for days; probes continue and their fills are visible separately. This experiment does not replace the Dev5 ledger or require an immediate user restart.

## Dev7: structural discovery experiment

The first four structural candidates replace four conditional funded slots in a new isolated `hypotheses-v5-structural.sqlite` ledger: 25 hand-coded base rules and 975 conditionals. Four identical mechanism probes are intentional validation mirrors (not four additional distinct rules). The total funded count remains 1,000; 256 probes remain separate; Dev6 validation still gates funded entries. No historical claims or real orders. Old ledgers remain unchanged.

- Cross-fiat parity: compare observed GBP-equivalent bid of an alternate quote pair against the preferred ask; a persistent discount narrowing may converge. No simultaneous hedge or claim of executable arbitrage.
- Dynamic beta residual recovery: fit asset/BTC return exposure to 24 preceding synchronized returns; test a subsequent asset-specific negative shock and partial reversal. Related to relative-price reversion but not a fixed ratio or threshold-only variant.
- Unexecuted quote displacement: detect downward quote moves with three zero executed-trade count intervals followed by actual resumption of activity and rebound. Unknown/missing counters are not zero.
- Asymmetric realized price impact: use positive observed cumulative native-volume increments, compare median upward/downward return per unit of turnover, and test sustained positive impact asymmetry. This is not signed trade flow.

All four use 30-second survey observations and 30–60 minute maximum holds; strict thesis and loss exits may occur sooner. The survey now consumes public ticker UTC-day cumulative transaction count and volume (Kraken Ticker fields `t[0]`, `v[0]`); reject counter resets, missing observations and time gaps. See https://docs.kraken.com/api-reference/market-data/get-ticker-information. Structural probes prioritize matching markets with fewer previous entries/evaluations, using persisted per-program activity rather than duplicating strategies by asset.

Same-entry passive benchmark: when a structural probe actually opens, record the identical modeled entry and predeclared fixed horizon. Close the passive comparator only on a later observed executable bid at/after that horizon with sufficient displayed depth. Pending comparisons survive restart; no fabricated exits. Matched outcomes are equal-weight asset/5-minute cluster means; this tests exit behavior versus a passive hold, not entry timing or a random-entry baseline. No use in funded authorization yet. Main portfolio remains cash. No validated positive expectancy.

The four candidates are structurally new research programs, not four proven independent economic effects. Beta-residual and parity both investigate forms of relative value and may overlap with older mechanisms; all remain unqualified. Random-time entry baseline, adaptive probe replacement, and 1,000 independent mechanisms remain future work.
