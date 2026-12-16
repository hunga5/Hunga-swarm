# V5 development status — 16 December 2026

Development code revision: 556ac0a8aff6f609da61b9bd449d9f1dd50b96ba (separate evolution-v5 branch). Do not deploy to the running V4 installation.

## Verified in the development environment

- 29 deterministic unit/regression tests passed: `python -m unittest -q test_swarm test_v5_guard test_market_survey test_broad_research`.
- Python compilation and dashboard JavaScript syntax checks passed. HTTP fixture tests passed for the local read-only report, coverage and research routes. This is not a browser visual validation or Windows live-feed test.
- V5 pre-fill invalidation rejection preserves cash/no fee; full precision trade prices and separate P&L/activity/coverage/research UI implemented. Correlated recent fills are grouped by parent-market-signal timestamp rather than counted as independent opportunities.
- Public Kraken catalog/full ticker batch survey implemented. Coverage reports observed, missing, invalid and unavailable rows; actual Kraken live market count has not been verified.
- Two market-wide shadow hypotheses (momentum continuation and selloff rebound) evaluate every eligible observed online pair with positive displayed depth, with recorded observations, pending entry checks, costed normalized returns and SQLite persistence. Tests include synthetic profitable and rejected outcomes, which are **not** evidence of an actual trading edge.
- Bounded synthetic workload on the development host: 1,000 fixture pairs × 12 cycles × 2 hypotheses = 24,000 evaluations. Mean cycle 0.027s, max 0.032s, database ~1.48 MB at end. Excludes network, real exchange rate, dashboard rendering, long-run storage and the funded cohort engine. Not a Windows PC performance measurement.

## Remaining blockers before release

- Live public feed verification on Windows, actual market counts and staleness, continuous reconnect/fault tests, resource and disk growth over a long run.
- Independent chronological replay and holdout tests, cost-qualified forecast/evidence instead of observed event thresholds, further genuinely distinct mechanisms and reduced correlated trade exposure.
- The legacy 1,000-account cohort still uses six hard-wired markets. The new broad market shadow engine is separate, not full-market funded account routing, and its outcomes are normalized quote-currency returns, not GBP portfolio profits.
- Agent accountability is implemented for legacy evaluations/rejections; actual autonomous experimental reassignment/replay and secure remote telemetry remain unfinished.
- No verified live positive expectancy, no verified profitable forward trade from this new broad engine, no real trading. All candidate qualification remains zero.

Keep V4 ledger and main branch untouched. V5 defaults to local port 8766 and separate databases. A seven-day experiment begins only after the release candidate is verified and launched.
