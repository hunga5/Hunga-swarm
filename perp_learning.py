"""Rolling evidence for isolated perpetual probes. Never moves money.

The SQLite fills ledger is the durable source of outcomes. Entry-time snapshots
are embedded in positions/fills by the engine. Evaluating a past timestamp uses
only fills closed strictly earlier. Returns are fractions of entry notional,
not margin. Gross P&L already includes executable spread and slippage.

Last three days are diagnostic only at each decision, eventually rolling into
validation. This is not a permanently untouched trial or a promotion gate.
"""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from statistics import fmean, stdev

DAY = 86400
LEGACY_FEE = .004
BUCKET = 30


@dataclass(frozen=True)
class Outcome:
    market: str
    opened: float
    closed: float
    gross: float
    net: float
    forecast: float | None


def _parent(name):
    return name.split("__", 1)[0]


def _parse(data, now):
    f = json.loads(data)
    family = _parent(f["hypothesis"])
    side, market = f["side"], f["market"]
    fee = f.get("fee_rate", LEGACY_FEE)
    opened, closed = f["opened"], f["closed"]
    amount = f["notional_gbp"]
    if (not family or not isinstance(market, str) or not market or side not in (-1, 1)
            or not 0 <= fee < 1 or not 0 <= opened < closed < now
            or opened < now - 90*DAY or not math.isfinite(amount) or amount <= 0):
        raise ValueError("unusable fill")
    gross, net = f["gross"]/amount, f["net"]/amount
    if not math.isfinite(gross) or not math.isfinite(net):
        raise ValueError("invalid return")
    prediction = f.get("expected_net", (f.get("learning") or {}).get("forecast_net"))
    if prediction is not None and not math.isfinite(prediction):
        raise ValueError("invalid prediction")
    return (family, side, fee), Outcome(market, opened, closed, gross, net, prediction)


def _average(group):
    forecasts = [x.forecast for x in group if x.forecast is not None]
    return Outcome(group[0].market, min(x.opened for x in group), max(x.closed for x in group),
                   fmean(x.gross for x in group), fmean(x.net for x in group),
                   fmean(forecasts) if len(forecasts) == len(group) else None)


@lru_cache(maxsize=1)
def _snapshot(db, now, last_id, version):
    # Append-only engine. Same-clock closes are deliberately inadmissible.
    groups = defaultdict(lambda: defaultdict(list))
    count = excluded = 0
    for (raw,) in db.execute("SELECT data FROM fills ORDER BY id"):
        try:
            key, row = _parse(raw, now)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            excluded += 1
            continue
        count += 1
        groups[key][row.market, int(row.opened//BUCKET)].append(row)
    rows = {key: sorted((_average(g) for g in by_asset.values()), key=lambda r: r.opened)
            for key, by_asset in groups.items()}
    return rows, count, excluded


def _read(db, now):
    if not math.isfinite(now):
        raise ValueError("invalid research timestamp")
    return _snapshot(db, now, db.execute("SELECT max(id) FROM fills").fetchone()[0],
                     db.execute("PRAGMA data_version").fetchone()[0])


def _blocks(rows):
    """Average assets together on the first day, omit later entries until
    those trades settle. Blocks cannot overlap, but can still be correlated."""
    blocks = []
    i = 0
    while i < len(rows):
        start = i
        stop = rows[start].opened + DAY
        while i < len(rows) and rows[i].opened < stop:
            i += 1
        block = _average(rows[start:i])
        blocks.append(block)
        while i < len(rows) and rows[i].opened < block.closed:
            i += 1
    return blocks


def _net(rows):
    return fmean(r.net for r in rows) if rows else None


def _score(key, rows, now, market=None):
    train_end, val_end = now - 14*DAY, now - 3*DAY
    train = [r for r in rows if r.closed < train_end]
    val = [r for r in rows if train_end <= r.opened and r.closed < val_end]
    test = [r for r in rows if val_end <= r.opened]
    a, b, c = map(_blocks, (train, val, test))
    history = a + b
    local = _blocks([r for r in train + val if r.market == market])
    # Conservative heuristic across a predeclared budget of 64 family/side
    # comparisons. Not a calibrated probability or a significance test.
    lower = None
    if len(a) >= 10 and len(train) >= 20:
        penalty = math.sqrt(2*math.log(64/.05)/len(a))
        lower = _net(a) - penalty*stdev(r.net for r in a)
    allocation, scale = "explore", .5
    if ((len(history) >= 5 and _net(history) <= 0)
            or (len(b) >= 3 and _net(b) <= 0)
            or (len(local) >= 3 and _net(local) <= 0)):
        allocation, scale = "reduce", .25
    elif (lower is not None and lower > 0 and len(b) >= 5 and _net(b) > 0
          and _net(b) > fmean(abs(r.net - _net(a)) for r in b)):
        allocation, scale = "prioritize", 1.
    # Frozen forecasts are scored against cash, including unsuccessful calls.
    paired = [r for r in c if r.forecast is not None]
    return dict(hypothesis=key[0], side=key[1], fee_rate=key[2],
                clusters=len(rows), train_blocks=len(a), validation_blocks=len(b),
                test_blocks=len(c), boundary_exclusions=len(rows)-len(train)-len(val)-len(test),
                local_blocks=len(local), local_net=_net(local),
                mean_net=_net(history), lower_net=lower,
                mean_gross=fmean(r.gross for r in history) if history else None,
                validation_net=_net(b), test_net=_net(c),
                forecast_net=_net(a) if lower is not None else None,
                scored_blocks=len(paired),
                forecast_mae=fmean(abs(r.forecast-r.net) for r in paired) if paired else None,
                cash_mae=fmean(abs(r.net) for r in paired) if paired else None,
                confidence=min(1., len(a)/10, len(train)/20, len(b)/5),
                allocation=allocation, risk_scale=scale,
                loss_blocks=sum(r.net <= 0 for r in history),
                cost_erased_blocks=sum(r.gross > 0 >= r.net for r in history))


def evidence(db, hypothesis, side, now, market=None, fee_rate=.0005):
    key = _parent(hypothesis), side, fee_rate
    rows, _, _ = _read(db, now)
    return _score(key, rows.get(key, []), now, market)


def summary(db, now):
    rows, n, excluded = _read(db, now)
    return dict(clusters=sum(map(len, rows.values())), outcomes=n, excluded=excluded,
                strategies=[_score(k, rows[k], now) for k in sorted(rows)],
                confidence_label="Sample coverage only, not win probability",
                scope="90 days, rolling 11-day validation and 3-day test. Probe sizing only.")
