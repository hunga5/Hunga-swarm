# V5 dev3 engineering record — 16 December 2026

Base: b13d6a5e1afaed6b499e6a3e416b8ff51fe52fb1 (dev2).
This development increment is not a release candidate.

## What changed

- Journal every broad survey cycle, including source failures and missing pairs; never silently bridge an observation gap in a feature window.
- Add displayed-liquidity replenishment as a distinct shadow hypothesis, including fill-time spread/depth validation.
- Keep dev2 outcomes stored but separate from dev3 outcome statistics; old pending signals are discarded and old open positions await observed exits.
- Expose per-market/hypothesis lifetime evaluations, warmup, missing data, actions and rejection counters on the Research dashboard.
- Add bounded, deterministic, read-only chronological replay: separate fresh engines and warmups, input fingerprint, unresolved positions, cost attribution and time-cluster counts. Replay cannot tune or promote a strategy and has no funded account effects.

## Verification

- Baseline: 29 passing tests.
- Dev3: 36 passing tests with `python -m unittest -q test_swarm test_v5_guard test_market_survey test_broad_research test_research_replay`.
- Python compilation and dashboard JavaScript syntax check passed.
- Synthetic benchmark in development environment: 1,000 fixture pairs x 12 cycles x three hypotheses = 36,000 evaluation opportunities; mean cycle 0.0583 s, maximum 0.0949 s; 12,000 quote rows replayed across two partitions in 0.5326 s. These are fixture workloads, not Windows or exchange performance, and show no evidence of profitable trading.
- Public Kraken API request from this development environment timed out; no live breadth, fills or profitability verified.
- Changes are paper-only; no exchange credentials, orders, fee reduction or access to the user's PC. Separate V5 ledgers; no V4 or main modification.

## Release blockers

- Verify actual feed quality, market-wide evaluation coverage and durable Windows operation.
- Expand beyond six GBP markets for funded paper execution; handle quote-currency conversion, allocation and exposure limits. Broad outcomes remain normalized shadow research.
- Establish genuinely independent event hypotheses from richer event/stream data rather than displayed quote proxies; calibrate cost-adjusted forecasts.
- Freeze hypotheses, input provenance and evaluation windows before collecting holdout evidence; replay has chronological separation but cannot establish that choices were made without prior knowledge. Coarse time clusters are not statistical independence.
- No cost-qualified candidate and no verified profitable live paper trade. A synthetic gain is not evidence.
- Sunday 20 December is a candidate handoff target, not an assertion of readiness. The separate seven-day forward paper experiment begins only when actual V5 is launched.
