"""Pure paper sizing. Each probe holds at most one isolated linear USD contract."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from math import floor, sqrt, isfinite
from statistics import mean

REASONS = {
    "basis-unwind": "A stretched perpetual premium or discount may narrow as crowded positions unwind.",
    "leader-response": "The lagging asset may catch up to the observed leader move.",
    "persistent-trend": "Sustained directional pressure with above-average participation may persist.",
    "compressed-range-break": "Price left a compressed range. Traders covering the break may extend it.",
    "failed-range-break": "An observed break returned inside the prior range. Late entrants may unwind.",
    "relative-rotation": "Excess movement versus Bitcoin may persist if capital keeps rotating.",
    "volume-exhaustion": "High-volume rejection followed by confirmation may signal exhausted flow.",
}


def executable(q, side, slip, tick):
    """Cross the book and round against the probe on both legs."""
    px = Decimal(str(q.ask if side == 1 else q.bid)) * (1 + side * Decimal(str(slip)))
    if not tick:
        return float(px)
    unit = Decimal(str(tick))
    return float((px/unit).to_integral_value(rounding=ROUND_CEILING if side == 1 else ROUND_FLOOR)*unit)


def tier(tiers, usd):
    return max((r for r in tiers if r[0] <= usd), key=lambda r: r[0])[1:]


def proposal(a, q, h, spec, now, fx, side, hours, learning, extra, *,
             fee, slip, max_cost, margin_cap):
    """Estimate capacity separately from a learned directional forecast.

    Budget stop risk first, then choose leverage to keep margin inside a
    fraction of the isolated account. No leverage multiplies expected edge.
    """
    name = a["hypothesis"]
    tick = spec["tick"]
    mid = (q.ask+q.bid)/2
    entry = executable(q, side, slip, tick)
    flat = executable(q, -side, slip, tick)
    if min(entry, flat) <= 0 or side not in (-1, 1):
        return None, "blocked by price"
    ranges = [max(b.h-b.l, abs(b.h-prev.c), abs(b.l-prev.c))/prev.c
              for prev, b in zip(h[-25:-1], h[-24:])]
    vol = mean(ranges)
    if not isfinite(vol) or vol <= 0:
        return None, "blocked by volatility capacity"
    # High volatility shortens the research horizon. This is a risk policy,
    # not a model claiming to know when the market will move.
    horizon = max(1., round(hours * min(1., .04/vol), 2))
    carry = max(0., side*q.rate*horizon/entry)
    cost = side*(entry-flat)/entry + fee*(1+flat/entry) + carry
    if cost > max_cost:
        return None, "blocked by cost"
    capacity = vol*sqrt(horizon)
    if capacity < 2*cost:
        return None, "blocked by volatility capacity"
    stop = min(.05, max(vol*1.25, 2*cost))
    target = max(2*cost, min(capacity, 2*stop))
    # Do not count a funding credit toward the loss budget. Treat the
    # displayed top level as an upper bound, never a guaranteed fill.
    balance = a["balance"]*fx
    if balance <= 0:
        return None, "insufficient probe capital"
    budget = balance*.01*learning["risk_scale"]
    depth = min(q.bid_size, q.ask_size)
    limit = min(budget/(stop+cost)/entry, .10*depth, spec["max_size"])
    unit = Decimal(10) ** -spec["precision"]
    qty = float((Decimal(str(limit))/unit).to_integral_value(rounding=ROUND_FLOOR)*unit)
    if qty <= 0:
        return None, "blocked by size/depth"
    # Use the more demanding tier at entry or a move to the target/stop.
    tiers = spec["tiers"]
    initial, maintenance = tier(tiers, qty*entry*(1+max(stop, target)))
    # Buffer for a second stop-sized gap. Confidence affects both stop
    # budget and available leverage. Use the least leverage required.
    required = max(initial, maintenance*(1+2*stop) + 2*stop + cost)
    ceiling = min(20, floor(1/required), 5+floor(15*learning["confidence"]) if learning["allocation"] == "prioritize" else 5)
    if ceiling < 1:
        return None, "blocked by margin"
    max_margin = balance*margin_cap
    limit = min(qty, max_margin*ceiling/entry)
    qty = float((Decimal(str(limit))/unit).to_integral_value(rounding=ROUND_FLOOR)*unit)
    if qty <= 0:
        return None, "blocked by margin precision"
    usd = qty*entry
    lev = next(i for i in range(1, ceiling+1) if usd <= i*max_margin+1e-9)
    buffer = (1/lev-cost-maintenance)/(1+maintenance)
    mark = getattr(q, "mark", None) or mid
    if buffer < stop or side*(mark/entry-1) <= -stop:
        return None, "blocked by mark risk"
    v = mean(b.v for b in h[-25:-1])
    facts = dict(bid=q.bid, ask=q.ask, bid_size=q.bid_size, ask_size=q.ask_size,
                 quote_time=q.time, hourly_funding_usd=q.rate, hourly_range=vol,
                 prior_24h=mid/h[-24].c-1, prior_6h=mid/h[-6].c-1,
                 volume_ratio=h[-1].v/v if v else None, context=extra)
    reason = REASONS.get(name) or extra.get("reason") or name.replace("-", " ")
    direction = "LONG" if side == 1 else "SHORT"
    thesis = (f"{direction} {a['market']}. {reason} "
              f"Move vs 24-bar reference {facts['prior_24h']:+.2%}, "
              f"hourly range {vol:.2%}, estimated costs {cost:.2%}. "
              f"Invalid at {stop:.2%} adverse movement or after {horizon:g}h.")
    expected = learning["mean_gross"] if learning["forecast_net"] is not None else None
    # Quoted costs are a gate. Training net already includes realized friction.
    net = learning['forecast_net']
    p = dict(account=a["id"], market=a["market"], hypothesis=name, side=side,
             direction=direction, entry=entry, quantity=qty, notional_gbp=usd/fx,
             leverage=lev, margin_gbp=usd/fx/lev, entry_fee=usd*fee/fx, fee_rate=fee,
             slip_rate=slip, tick=tick, tiers=tiers, entry_fx=fx,
             opened=now, signal_bar=h[-1].t, hold_hours=horizon, thesis=thesis,
             evidence=facts, learning=learning, cost_fraction=cost,
             expected_move=expected, expected_net=net, leverage_ceiling=ceiling,
             maintenance_rate=maintenance, liquidation_buffer=buffer,
             stop_price=entry*(1-side*stop), target_price=entry*(1+side*target))
    return p, "opened adaptive paper probe"
