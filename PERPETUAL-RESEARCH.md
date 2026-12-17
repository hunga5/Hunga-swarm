# HUNGA SWARM · Adaptive perpetual research preview

[Current installation, checks and limits](OVERHAUL.md). Paper only. The older build notes below describe previous versions and are retained for historical reference.

---

# Evolution V5 — long-horizon perpetual research pilot

The default dashboard.py launcher now runs a separate paper-only perpetual
research engine. It does **not** start the old spot agents or sub-minute
shadow market workers. Existing V5 ledgers/reports remain on disk and are
not migrated, deleted, or credited to the new pilot.

Run `py -3 dashboard.py`, then open http://localhost:8766.
The API is at /api/report (or /api/perps). The old report/export files are
still readable from their original folder. A new extracted folder begins
a fresh pilot; keep it if you want to resume its balances and open trades.

## Scope

Six actual Kraken public USD perpetuals: BTC, ETH, SOL, XRP, ADA, DOGE.
Five rule families (momentum persistence, range compression release, failed
range break, relative rotation, volume exhaustion). BTC cannot be relative
to itself. 29 market/hypothesis combinations at 5x: 29 active separate £500 simulated
research accounts. Earlier 1x accounts are retired without erasing history;
existing positions may settle naturally, but no retired account can re-enter.
**Five implemented hypotheses, not 29 unique strategies and not 1,000.**
No promoted strategies. The separate £500 main account stays unallocated.

Completed hourly candles provide context; current public perpetual bid/ask
midpoints trigger decisions throughout the hour, nominally every five seconds
plus request latency. During hourly candle refresh (six sequential requests),
funding recovery or network failures, scans can be slower. Prior-hour volume
is context, never fabricated live volume. Failed range breaks use only actually
observed intrahour quote extrema, reset on gaps/restart. An eligible account
may retry a cost/depth-blocked signal within the same hour, but at most one
entry per hour per account; re-entry after closing in that hour is prohibited.
No historical fills. Entry price is observed ask/bid plus modeled slippage.
The scheduled position horizons remain 12, 24 and 48 hours; emergency adverse
price or margin-stress exits remain possible. Missing/stale context and
execution quotes block entry, and missing funding/depth can defer exits.
FX snapshots are refreshed at least every 60 seconds during healthy operation;
a failed poll backs off for 30 seconds. No paid data or provider bypass.

Existing databases receive additive columns for last scan, entry status and
entry-hour lock. Previous balance/positions/history are retained. Upgrade
source files in the same folder after stopping the old process.

The active cohort uses 10% of realized account balance as modeled position
margin, 5x gross notional relative to margin, actual contract
quantity precision and displayed bid/ask depth, slippage assumption
0.1% per leg, deliberately conservative 0.4% fee per leg inherited from
earlier SWARM research (not a claim about current exchange fees).
Entry cost screen checks quoted spread plus both fees/slippage against
1.2%; the volatility-capacity screen is not a calibrated edge forecast.
USD P&L is translated to GBP at observed GBP/USD midpoint. Funding is
estimated from public hourly USD-per-unit funding rates, prorated across
the observed holding interval; missing rate hours are not filled with
zero. Actual exchange funding settlement, fees, precise liquidation
rules, queue position, execution latency, account-wide leverage, gap
liquidation and FX transaction costs are not reproduced. 5% of current
notional is a conservative modeled maintenance threshold, not a real
exchange rule. Losses can exceed modeled position margin in gaps; no
real orders or claims of available retail derivatives access. Bar-based
direction signals are unvalidated. Leverage changes risk and P&L
magnitudes, not strategy diversity or fee-adjusted expectancy.

Per-account positions and realized balance changes persist transactionally
in perp-forward.sqlite (WAL). Synthetic tests persist to separate synthetic
filenames. Report JSON is published atomically after each cycle. No
promotion, reinvestment into main portfolio, or claim of profitability.
Keep the local computer running; interrupted observations cannot be
reconstructed as forward fills.

Sources:
- https://docs.kraken.com/api-reference/market-data/get-tickers
- https://docs.kraken.com/api-reference/candles/market-candles
- https://docs.kraken.com/api-reference/historical-funding-rates/historical-funding-rates
- https://docs.kraken.com/api-reference/instrument-details/get-instruments
