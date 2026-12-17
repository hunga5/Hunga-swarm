"""Isolated hourly-bar research; never touches the running swarm or its ledger.

Fixed, exploratory hypotheses. Kraken OHLC is not executable quote history;
spread and slippage are assumptions, not measured fills. No real orders.
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
from statistics import mean
import time
from urllib.request import urlopen

MARKETS = ("XBTGBP", "ETHGBP", "SOLGBP", "XRPGBP", "ADAGBP", "LINKGBP", "LTCGBP", "DOTGBP")
HOUR = 3600
LOOKBACK = 48
HOLD = 12
FEE = .004
FRICTION = .0015  # assumed half-spread + slippage per leg
# Frozen before historical evaluation; no optimization on this sample.
NAMES = ("trend-persistence", "volume-rejection", "compression-breakout",
         "relative-strength-rotation", "volume-absorption", "failed-breakdown")


@dataclass(frozen=True)
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float


def parse_response(payload, fetched_at):
    if payload.get("error"):
        raise ValueError(str(payload["error"]))
    series = [v for k, v in payload["result"].items() if k != "last"]
    if len(series) != 1:
        raise ValueError("Expected exactly one pair")
    bars = []
    # Kraken's final row is provisional even if our wall clock says otherwise.
    for row in series[0][:-1]:
        t, o, h, l, c, _, v, _ = row
        b = Bar(int(t), float(o), float(h), float(l), float(c), float(v))
        if b.t + HOUR > fetched_at:
            continue
        if (b.t % HOUR or not all(math.isfinite(x) for x in (b.o, b.h, b.l, b.c, b.v))
                or not (0 < b.l <= min(b.o, b.c) <= max(b.o, b.c) <= b.h)
                or b.v < 0 or (bars and b.t <= bars[-1].t)):
            raise ValueError("Invalid or unordered OHLC row")
        bars.append(b)
    return bars


def fetch():
    result = {}
    for market in MARKETS:
        with urlopen(f"https://api.kraken.com/0/public/OHLC?pair={market}&interval=60", timeout=25) as response:
            payload = json.load(response)
        result[market] = {"received_at": int(time.time()), "payload": payload}
        # Fail closed rather than silently drop a market.
        if not parse_response(payload, result[market]["received_at"]):
            raise ValueError(f"No complete bars for {market}")
        time.sleep(1.1)
    return result


def contiguous(bars):
    return all(y.t - x.t == HOUR for x, y in zip(bars, bars[1:]))


def signals(history, btc):
    """Only completed, contiguous bars through the signal bar are visible."""
    if len(history) != LOOKBACK or not contiguous(history):
        return set()
    b = history[-1]
    prev = history[:-1]
    volume = mean(x.v for x in prev[-24:])
    if volume <= 0 or b.v <= 0:
        return set()
    relative_volume = b.v / volume
    r24 = b.c / history[-25].c - 1
    r6 = b.c / history[-7].c - 1
    ranges = [(x.h-x.l)/x.c for x in prev]
    typical_range = mean(ranges[-24:])
    recent_low = min(x.l for x in prev[-24:])
    found = set()
    if r24 > .025 and r6 > .008 and b.c > b.o and relative_volume >= 1:
        found.add("trend-persistence")
    if (b.l < b.o * .98 and b.c > b.l * 1.015 and
            b.c > b.o * .995 and relative_volume >= 2):
        found.add("volume-rejection")
    if (mean(ranges[-6:]) < .65 * mean(ranges[-30:-6]) and
            b.c > max(x.h for x in prev[-12:]) and relative_volume >= 1.5):
        found.add("compression-breakout")
    benchmark = btc.get(b.t)
    benchmark_old = btc.get(history[-25].t)
    if benchmark and benchmark_old and r24 > .01 and r24 - (benchmark.c/benchmark_old.c-1) > .025 and r6 > 0:
        found.add("relative-strength-rotation")
    if (r24 < -.03 and relative_volume >= 2 and
            (b.h-b.l)/b.c < typical_range and b.c >= b.o):
        found.add("volume-absorption")
    if b.l < recent_low and b.c > recent_low and r24 < 0 and b.c > b.o:
        found.add("failed-breakdown")
    return found


def net_return(entry, exit_, friction=FRICTION):
    return exit_*(1-friction)*(1-FEE)/(entry*(1+friction)*(1+FEE))-1


def opportunities(bars, btc, start, end):
    """Return feasible schedules independent of strategy signals.

    Signal at bar close, enter next open, exit HOLD bars later. Both
    executions inside the partition. Future bars are used only for outcome
    measurement and identifying missing observations, never for signals.
    """
    out = []
    for i in range(LOOKBACK-1, len(bars)-HOLD-1):
        entry, exit_ = bars[i+1], bars[i+1+HOLD]
        if entry.t < start or exit_.t >= end:
            continue
        history = bars[i-LOOKBACK+1:i+1]
        if not contiguous(bars[i-LOOKBACK+1:i+HOLD+2]):
            continue
        if entry.v <= 0 or exit_.v <= 0:
            continue
        out.append((entry.t, exit_.t, entry.o, exit_.o, signals(history, btc)))
    return out


def summarize(rows):
    clusters = defaultdict(list)
    for entry, exit_, op, cp, _ in rows:
        clusters[entry//(HOLD*HOUR)].append(net_return(op, cp))
    cluster_means = [mean(v) for v in clusters.values()]
    nets = [net_return(r[2], r[3]) for r in rows]
    return {"trades": len(rows), "wins": sum(n > 0 for n in nets),
            "mean_net_pct": 100*mean(nets) if nets else None,
            "clusters": len(clusters), "cluster_mean_net_pct": 100*mean(cluster_means) if clusters else None,
            "stress_mean_net_pct": 100*mean(net_return(r[2], r[3], FRICTION*2) for r in rows) if rows else None}


def evaluate_partition(data, start, end):
    btc = {b.t: b for b in data["XBTGBP"]}
    by_market = {m: opportunities(bars, btc if m != "XBTGBP" else {}, start, end)
                 for m, bars in data.items()}
    results = {}
    for name in NAMES:
        selected = []
        baseline_parts = []
        for market, entries in by_market.items():
            last_exit = -1
            picks = []
            for row in entries:
                if name in row[4] and row[0] >= last_exit:
                    picks.append(row)
                    last_exit = row[1]
            selected.extend(picks)
            if picks:
                # Expected uniform random entry, matched market and hold.
                # Not a Monte Carlo p-value, not a claim of independence.
                baseline_parts.extend([mean(net_return(r[2], r[3]) for r in entries)]*len(picks))
        stats = summarize(selected)
        stats["matched_random_expected_net_pct"] = 100*mean(baseline_parts) if baseline_parts else None
        stats["cash_net_pct"] = 0.0
        stats["markets_with_trades"] = sum(any(name in row[4] for row in entries) for entries in by_market.values())
        results[name] = stats
    passive = {}
    for m, bars in data.items():
        window = [b for b in bars if start <= b.t < end and b.v > 0]
        passive[m] = 100*net_return(window[0].o, window[-1].o) if len(window)>1 else None
    return {"start": start, "end": end, "results": results, "passive_full_window_net_pct": passive}


def evaluate(raw):
    if set(raw) != set(MARKETS):
        raise ValueError("Dataset must contain all frozen markets")
    data = {m: parse_response(v["payload"], v["received_at"]) for m, v in raw.items()}
    if any(len(bars) < 250 for bars in data.values()):
        raise ValueError("Insufficient hourly history")
    start = max(b[0].t for b in data.values()) + LOOKBACK*HOUR
    end = min(b[-1].t for b in data.values()) + HOUR
    split = start + int((end-start)//HOUR*.7)*HOUR
    if not start < split < end:
        raise ValueError("No common research period")
    train = evaluate_partition(data, start, split)
    test = evaluate_partition(data, split, end)
    shortlist = []
    for name in NAMES:
        a, b = train["results"][name], test["results"][name]
        if all(s["clusters"] >= 12 and s["cluster_mean_net_pct"] > 0
               and s["mean_net_pct"] > max(0, s["matched_random_expected_net_pct"])
               and s["stress_mean_net_pct"] > 0 for s in (a, b)):
            shortlist.append(name)
    return {"mode": "historical exploratory OHLC; NOT forward fills or validation",
            "data_sha256": hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest(),
            "fee_per_leg": FEE, "assumed_friction_per_leg": FRICTION, "hold_hours": HOLD,
            "bars_per_market": {m: len(b) for m,b in data.items()},
            "train": train, "holdout": test, "research_shortlist_only": shortlist}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--fetch", action="store_true")
    source.add_argument("--input", type=Path)
    p.add_argument("--save-data", type=Path)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    raw = fetch() if args.fetch else json.loads(args.input.read_text())
    if args.save_data:
        args.save_data.write_text(json.dumps(raw))
    report = evaluate(raw)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
