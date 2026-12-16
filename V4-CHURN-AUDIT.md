# V4 churn investigation — V5 release blocker

Source audit (V4 main branch, December 2026). These are code-confirmed failure modes, not a claim to have inspected a particular local live trade ledger.

- `cloud_engine.py`: a signal sets pending_at on one quote cycle. At the next valid quote, the fill checks time, spread, available size and balance, but does not revalidate the economic thesis before entering. On subsequent quotes the invalidation predicate can immediately queue an exit, which pays a second fee. A transient event does not necessarily need to recur at fill time, so use a clearly defined event validity/invalidation check, not a blanket requirement to repeat the signal.
- Fixed 0.4% fee on each side and 0.03% adverse slippage on each side, plus bid/ask spread. A nearly flat £50 simulated position costs roughly £0.43 before spread, or about £0.58 with a 0.3% spread, with exact amounts depending on fill prices. A 0.04% short-window signal threshold is an event detector, not a return forecast; it cannot by itself justify those costs.
- `strategies.py`: XRP cross-sectional rotation uses a short-window ranking event. Its conditional challengers share that parent event and XRP market. A single event can therefore produce many near-identical paper trades, all exiting when relative rank or contextual conditions reverse. Economic independence and sample independence cannot be inferred from account count.
- `dashboard.html`: entry and exit prices are formatted as GBP currency to two decimal places. XRP prices displayed as equal can actually differ; use the instrument's price precision instead.

## Required V5 fixes and tests
1. Separate detection, pre-fill validation and execution. Never enter a stale/invalid thesis or unobserved market; record precise rejection reasons and test event-to-fill reversals. Do not disable valid risk exits or impose an arbitrary minimum holding period just to conceal churn.
2. Estimate round-trip cost at signal and fill, including bid/ask, both fees, slippage, depth and latency. Require a calibrated, independently validated gross-return estimate (with uncertainty) to exceed expected costs plus a margin before an experiment can become a cost-qualified candidate. Keep exploratory control/shadow observations separate; do not invent return forecasts or force volume.
3. Report gross price P&L, fees, total modeled execution costs, net P&L, holding time, full precision entry/exit, thesis id, signal timestamp, source observations and specific exit invalidation. Distinguish spread/slippage estimates from accounting amounts and avoid double-counting costs.
4. Group correlated simultaneous trades by parent mechanism, market, event and direction. Show both per-account paper results and distinct opportunity clusters. Distinguish repeated signals from repeated independent evidence. Test with multiple conditional agents responding to one XRP event.
5. Add signal re-entry/churn diagnostics, cooldown or event-identity deduplication where justified, and out-of-sample net expectancy by mechanism and cost regime. Do not tune and then declare success on the same sampled events.
6. Preserve V4 as a baseline. Keep its existing ledger intact, and compare V5 against V4 using independent chronological data. A week is only an initial research checkpoint, never proof of profitability.

The release candidate must demonstrate these tests using deterministic simulated fixtures before live-paper Windows verification. This note records requirements, not implemented fixes.
