# Offline hourly research — first exploratory run (17 December 2026)

The Dev7 paper engine is unchanged. This optional tool is not a live strategy
registry expansion, not a replacement for probe qualification, and never
reads or writes agent accounts, sends orders or needs credentials.

Run from an extracted evolution-v5 folder:

```powershell
py -3 historical_research.py --fetch --save-data hourly-data.json --output hourly-research.json
```

Repeat exactly on the saved public response data using:
```powershell
py -3 historical_research.py --input hourly-data.json --output hourly-research.json
```

Eight preselected Kraken GBP spot pairs, 720 completed hourly bars each,
5,760 bars total. The final provisional bar from each public OHLC response
was excluded. Data retrieval and evaluation succeeded locally on 17 December.
The SHA-256 of the canonical raw JSON is
`7cd57a139ee8f5a112d1699674bcd77ab6694556883ee168effdfd9d1f18ca2e`.
The raw response is not committed; the result JSON is included.

The frozen six candidate rules are longer-horizon bar research hypotheses;
some are related to existing quote mechanisms and are not counted as novel
live mechanisms. Signals use completed bars; next-open entry and 12-hour
exit, no overlapping positions per market per hypothesis; gaps excluded.
The chronological split is fixed 70/30 after warm-up. No parameter tuning.
No trade crosses the split. The holdout tests a single interval, not a
monthly forward qualification. The baseline is the expected uniform random
entry return, matched by asset, horizon and trade counts, not a significance
test. A separate full-window passive baseline is reported and is not a
matched-horizon comparison. Entries in the same 12-hour UTC bucket are
grouped across markets within each hypothesis; clusters reduce but cannot
eliminate dependence. Historical data availability (including missing/zero
volume exit bars) can bias the sample. Candle opens are not executable
quotes: 0.4% fee per leg plus assumed 0.15% friction per leg, doubled in the
stress test; no order size/depth capacity, latency, funding or tax model.
These are hypothetical historical results, never forward paper fills.

Training: 19 Nov 01:00 UTC to 8 Dec 15:00 UTC. Held-out: 8 Dec 15:00 UTC
to 17 Dec 01:00 UTC. 145 training and 45 held-out closed hypothetical trades;
42 and 13 positive closes respectively. Correlated results across candidates
are not independent. No candidate was eligible for a research shortlist.

| Candidate | Held-out trades | Wins | Mean net/trade | Matched random |
|---|---:|---:|---:|---:|
| Trend persistence | 7 | 1 | -1.77% | -1.04% |
| Volume rejection | 0 | 0 | n/a | n/a |
| Compression breakout | 3 | 0 | -1.39% | -1.41% |
| Relative strength rotation | 13 | 3 | -0.88% | -0.50% |
| Volume absorption | 1 | 0 | -0.94% | -1.57% |
| Failed breakdown | 21 | 9 | -0.91% | -1.30% |

Failed breakdown outperformed its matched random expectation in the holdout
but was still negative after costs, and did not pass training or the sample
threshold. Do not promote it. The next evaluation must use new unseen data;
repeatedly optimizing against this holdout would invalidate it.

Tests: `python -m unittest discover -q` passed 63 tests, including seven
new tests for chronology, cost arithmetic, missing bars, clustering and
baseline. Synthetic unit fixtures are distinct from the actual public
historical OHLC run.
