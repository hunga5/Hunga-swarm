# SWARM Evolution V5 — release acceptance and engineering handoff

Target: release candidate by 2026-12-20 (Europe/London). Paper-only, local-first. This is a specification, not evidence of completed implementation.

## 1. Market discovery and coverage
- Discover every active public spot pair supported by the integrated venue(s) using public market metadata; refresh the catalog automatically. Never silently drop a pair. Distinguish assets, venues and trading pairs; no claim of covering every cryptocurrency globally.
- Begin with Kraken's full crypto spot catalog; evaluate further venues and public derivative feeds after documenting coverage, limits, data permissions and connection behavior. Never require private exchange keys.
- Ingest one shared feed; distribute normalized events to agents. Prefer event streams, reconnect with backoff, deduplicate events, track gaps and stale markets individually, and recover with fresh snapshots. Use lighter broad-market quotes for all covered markets and deeper feeds where supported and needed.
- Dashboard must show discovered, subscribed, receiving fresh data, eligible for simulation, and actually evaluated pairs/assets, plus exclusion reasons. Never confuse discovered with evaluated coverage.
- Benchmark throughput, memory, data volume and queue delay on the Windows host; enforce bounded queues and expose saturation instead of silently dropping work.

## 2. Agent accountability and research
- Keep 1,000 funded virtual research accounts and a separate challenger cohort. Existing V4 has 21 base mechanisms and 979 conditional challengers; don't call them 1,000 independent economic mechanisms.
- Each funded/probe strategy instance records heartbeat, last successful evaluation, total and recent evaluations, distinct markets evaluated, signals, no-signal and blocked reasons, positions monitored, completed trades, experiment results and errors.
- Distinguish observing, evaluating, researching, managing position, warmup, stale data, blocked and stalled. A legitimate decision not to trade is productive when recorded; no forced trade quotas.
- Replace hard-wired single-market strategy bindings with explicit compatible market selection; preserve strategy provenance, risk/position controls, and deterministic reproducibility. Quantify behavioral overlap and effective hypothesis diversity.
- Add a bounded independent replay research queue using locally recorded events, explicit train/holdout partitions, versioned hypothesis definitions, test counts, coverage, results and failure reasons. Generate new hypothesis families only where supported by appropriate data.
- Candidate retirement/promotion must require adequate cost-adjusted sample and a chronological untouched holdout. Preserve incumbent history, avoid look-ahead and selection bias, and never promote purely due to high trading frequency.

## 3. Paper execution, P&L and validation
- Strictly paper only; no real exchange orders, private keys, withdrawal or brokerage integration. Keep the main allocation cash-only until explicitly designed and validated.
- Account for fees, spread, slippage, available depth, delay, stale quote rejection and partial fills where simulated; disclose unmodeled effects. Convert non-GBP marks to a consistent accounting currency using timestamped rates and reject unsupported conversions.
- Separate realized/unrealized P&L, fees, open positions, closed fills, equity, drawdown, net expectancy, sample size and strategy-generation results. Keep funded cohort and experimental probe totals separate. Do not interpret aggregate virtual funds as one investable portfolio.
- Include a dedicated P&L view, sortable/searchable agent activity and individual trade/decision details, market coverage, evolution and system health. Refresh with explicit timestamps and stale warnings.
- Test for correlated strategies, overlapping simulated liquidity, false-positive research selection and performance relative to simple baselines.
- Seven-day forward experiment starts at actual verified V5 launch, not the spec date. Log version, start time, outages, coverage, benchmark, daily results and all changes. A week is exploratory, not proof of profitability. Keep live paper outcomes separate from replay results and any tuned in-sample results.

## 4. Reliability and safe deployment
- Build on a separate branch. Preserve V4 main branch and do not alter the user's running process or ledger. Use a new versioned V5 ledger or a tested, explicit migration with verified backups; never run two writers on one ledger. Preserve auditability and export V4 separately.
- Test deterministic replay, stale/faulted feeds, recovery and persistence, duplicate/out-of-order events, accounting, market discovery, per-agent telemetry, dashboard correctness and bounded compute. Test localhost startup on Windows and paper-only safety before calling it a release.
- Local read-only API by default. Remote status is optional and must be a separate authenticated outbound telemetry path with redacted aggregate stats, no shell access, no public ledger and no secrets in this repository.
- Use a documented upgrade/rollback procedure and a stable ledger schema. Do not deploy a candidate to a running PC automatically.

## 5. Release sequence and handoff
- Dec 16: market catalog/ingestion, coverage accounting, tests.
- Dec 17: market-aware scheduler, agent activity/experimentation and P&L views.
- Dec 18: execution and replay checks, reliability and diversity tests.
- Dec 19: integration, load/fault tests, Windows setup and rollback.
- Dec 20: candidate review and handoff; explicitly list gaps and unverified tests. Release date is a target, not a guarantee.

Handoff should contain: working source and exact revision, architecture/data flow, setup/upgrade/rollback steps, test commands/results, actual coverage measurements, known limitations, paper-only invariants, and the seven-day evaluation protocol. Reviewers should seek bugs and false positives before increasing complexity. Future equity/prediction-market adapters are separate research projects; expansion is not in itself evidence of an edge.
