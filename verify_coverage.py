"""Read-only connectivity check. Two market snapshots, no ledger, no positions."""
import json
import time
from perp_engine import BASE, get, get_specs, quotes, timestamp
from perp_universe import screen


def check():
    specs, rejected = get_specs()
    snapshots = []
    for i in range(2):
        if i:
            time.sleep(5)
        payload = get(BASE+"/derivatives/api/v3/tickers")
        now = time.time()
        issues = {}
        book = quotes(payload, now, issues)
        _, warm, coverage = screen(specs, rejected, book, {}, now, issues)
        snapshots.append(dict(server=timestamp(payload["serverTime"]), received=now,
                              discovered=coverage["discovered"], supported=len(specs),
                              monitored=coverage["monitored"], awaiting_context=len(warm)))
    print(json.dumps(snapshots, indent=2))
    if snapshots[1]["server"] <= snapshots[0]["server"] or min(s["monitored"] for s in snapshots)<30:
        raise SystemExit("Coverage not verified: need two advancing snapshots with 30+ fresh markets each.")
    print("Quote coverage only. Hourly context, FX, entries and profitability unverified.")


if __name__ == "__main__":
    try:
        check()
    except Exception as error:
        raise SystemExit(f"Coverage not verified: {type(error).__name__}: {error}") from None
