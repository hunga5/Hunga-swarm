# Adaptive perpetual research preview

Development build on evolution-v5. No external AI service, private exchange account, real orders or automatic promotion. Local Python and an awake computer with internet access are required. Existing installations do not update automatically.

## Windows checks and installation

Use Python 3.12 and a clean extracted copy of this branch. The perpetual runner uses the standard library. Install requirements for the full legacy test suite. In PowerShell from the extracted directory:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 -m unittest discover -q
py -3.12 verify_coverage.py
py -3.12 paper_check.py --scans 18
```

The coverage check takes two public snapshots. It fails below 30 fresh quotes or if exchange time does not advance. The bounded experiment creates a separate paper-check-* directory, with JSONL checkpoints, report and SQLite ledger. It ends without liquidating. A zero count during hourly context warmup is normal. Check for feed errors, advancing timestamps and how many markets actually become eligible. Never copy this temporary trial into a main ledger.

For a separate continuous experiment, the command is `py -3.12 dashboard.py`. Open http://127.0.0.1:8766 in a browser. The Python process must stay running. Closing ChatGPT or the browser has no effect. Ctrl+C stops it. There is no auto-start after a reboot. Do not expose the localhost service.

For an upgrade, stop the previous process first and back up its entire directory including SQLite, WAL and SHM files. Keep the backup separate. To resume existing research, copy the full stopped perpetual database file set into a fresh code directory before launch. Only run one writer. Existing fixed 1x/5x probes become exit-only, retaining balances, historical costs and positions. New adaptive IDs use separate £500 research balances. The $500 main control stays cash only. No probe transfers. For rollback, stop the preview and use the untouched backup with its matching code. Do not run old code against a migrated ledger.

## What changes

* Kraken linear USD PF contracts are discovered at startup and nominally every five minutes. Only supported crypto contracts with validated sizing and margin specs can enter. Quote snapshots target five seconds plus network time. One background worker stages 72 completed hourly candles per market, prioritising Bitcoin and ranked candidates. Low recent volume, wide spread, insufficient depth, stale data and missing context block entry. Screen rank describes liquidity and movement, never expected profit.
* Five existing families plus two experimental signals. Basis unwind checks shrinking premium or discount, funding sign and falling open interest. Leader response checks whether Bitcoin moves preceded follower returns in two successive windows. These rely on time-aligned five-minute samples, no historical gap filling. The correlation screen is exploratory. A five-minute relationship may not hold over the position horizon.
* Each market and hypothesis has a persistent probe. Re-evaluation continues within the hour. After a close the signal must clear. The decision record and position commit together. The holding limit shortens with volatility. Targets, stops and modeled maintenance breaches may close earlier. A price stop is a risk proxy, not proof of economic invalidation.
* Margin is capped at 5% of each probe. Stop risk budget ranges from 0.25% to 1% before gaps. The smallest sufficient integer leverage is chosen under tier, risk and evidence caps. Only prioritised research may exceed 5x, up to 20x. Model assumptions for new entries include 0.05% taker fees and 0.10% adverse slippage per side, quoted spread, tick rounding, hourly prorated funding and GBP translation at midpoint. Full exit depth is required. No partial fills, execution delay, queue simulation, FX conversion fees, shared collateral or exact exchange liquidation. Concurrent probes can reuse liquidity. FX outages pause valuation and execution. A stale position can have an unknown exit value.
* Adaptive sizing uses previous closed outcomes grouped by family, direction, fee, symbol and 30-second event, then non-overlapping time blocks. The 90-day rolling window reserves 11 days for validation and the latest three days for diagnostics. Evidence can age into another window. This is not a permanently sealed holdout. A conservative comparison penalty and cash forecast benchmark are heuristics. Confidence measures sample coverage. Forecasts stay absent while data are insufficient. Closed-only samples can be biased. Signals remain coded rules. No automatic invention of strategies or main-book qualification.
* Kraken Status incidents are timestamped and compared with observed midpoints where available. No news orders. J7 is disconnected. There is no authenticated J7 feed or token storage in this release. No Coinbase execution, liquidation stream or cross-venue arbitrage.

## Verification

The expanded tests include 100 synthetic markets, long and short entries, same-hour re-evaluation, restart deduplication, modeled costs, legacy settlement, missing data and rolling validation. The dashboard reads only the forward report. The local coverage_log table keeps 30 days of successful scan counts. Candles and quotes are sampled, not a tick archive. Existing spot and offline research remain available separately.

### 17 December 2026 development run

Baseline 74 tests, preview 95 tests passing on Python 3.12. A bounded run against public Kraken endpoints completed 18 cycles over 144 seconds from first to last receipt. At the last snapshot 195 candidate symbols were discovered, 40 monitored, 27 eligible. 236 provisioned probes, 36 open across 22 markets, 32 long and 4 short. All had a recorded thesis. Leverage ranged from 1x to 5x. No closed trades. The 32 available exit estimates summed to −£9.37 net. Four stale or missing quotes prevented a full mark. The $500 control remained untouched. The open probes used four existing mechanisms. This short window cannot validate either new signal or the learning policy.

After adding scan logging and the Bitcoin context guard, a separate three-cycle check reached 41 monitored and 3 eligible with 2 open, 0 closed. Do not pool the runs. The 100-market test is synthetic. A JS DOM stub exercised all four views and the thesis dialog. Full browser layout, Windows deployment, uptime and profitability remain unverified.
