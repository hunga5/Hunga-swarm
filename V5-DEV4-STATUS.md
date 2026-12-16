# V5 Dev4 — verification record
Base: evolution-v5 source archive at 3c4a0bc49bf919366abd0d228d3df5a451a87933.
Local-only update; main and Render untouched. All execution is paper-only.

- Actual Kraken public catalog/ticker snapshot: 1,440 catalog rows, 1,430 observed quotes, 620 normalized eligible preferred asset/pair choices (GBP, USD, EUR with observed conversion). Eligibility is not evidence of trade activity.
- 201 funded and 20 experimental programs can route market-local quote hypotheses through the expanded survey; the others retain their original feed requirements. These are program counts, not counts of independently proven hypotheses or forward-active agents.
- Baseline 36 tests passed; expanded suite 40 tests passed, including synthetic execution on 12 non-original assets, duplicate parent/market claims, costs, stale/missing feed and restart handling, and preservation of old ledgers. Synthetic trades are not forward fills.
- No access to the user's local running process or its ledger; no fresh forward fills verified for this release. No profitability claim. No real orders or paid services.
- Expanded ledger is isolated; automatic promotions paused until a matched-market chronological holdout exists. Main portfolio remains cash.
