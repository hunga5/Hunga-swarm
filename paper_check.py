"""Bounded, isolated forward check. Never writes the dashboard ledger."""
from collections import Counter
from pathlib import Path
from tempfile import mkdtemp
import argparse
import json
import time
from perp_engine import Research, cycle, POLL_SECONDS


def checkpoint(r):
    c = r["coverage"]
    positions = r["positions"]
    marks = [p["unrealized"] for p in positions]
    missing = marks.count(None)
    return dict(received=r["updated"], exchange=c["ticker_at"],
                discovered=c["discovered"], monitored=c["monitored"], eligible=c["eligible"],
                trading=c["trading"], accounts=r["accounts"], opened=len(positions),
                directions=Counter(p["direction"] for p in positions),
                leverage=Counter(p["leverage"] for p in positions),
                thesis_count=sum(bool(p.get("thesis") and p.get("evidence")) for p in positions),
                closed=r["closed"], realized_gbp=r["realized"], missing_marks=missing,
                unrealized_gbp=None if missing else round(sum(marks),6),
                main_usd=r["main_usd"], errors=c["feed_errors"])


def run(n):
    root = Path(mkdtemp(prefix="paper-check-",dir="."))
    print("Isolated ledger", root, flush=True)
    e = Research(root)
    bars, specs, fx = {}, {}, {}
    refresh = 0
    try:
        with (root/"check.jsonl").open("x") as log:
            for i in range(n):
                if i:
                    time.sleep(POLL_SECONDS)
                due = time.monotonic() >= refresh
                row = checkpoint(cycle(e,bars,specs,due,fx))
                if due:
                    refresh = time.monotonic()+300
                line = json.dumps(row,allow_nan=False)
                print(line,flush=True)
                print(line,file=log,flush=True)
                if "catalogue" in row["errors"] or row["thesis_count"]!=row["opened"]:
                    raise SystemExit("Failed discovery or incomplete thesis")
    finally:
        e.db.close()
    print("Stopped. Open probes are frozen at the last snapshot. No settlement or promotion.")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--scans",type=int,default=18)
    args=cli.parse_args()
    if not 2<=args.scans<=500:
        cli.error("Use 2 to 500 scans")
    run(args.scans)
