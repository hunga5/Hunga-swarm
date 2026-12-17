"""Public Kraken linear USD perpetual catalogue, quality screens and warmup."""
from datetime import datetime
import math
import re
from threading import Condition, Thread
import time

SYMBOL = re.compile(r"PF_[A-Z0-9]{1,40}USD")
MIN_VOLUME_USD = 100_000
MIN_DEPTH_USD = 100
MAX_SPREAD_BPS = 20


def timestamp(s):
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return dt.timestamp()


def check_response(payload, now):
    stamp = timestamp(payload["serverTime"])
    if payload.get("result") != "success" or not -2 <= now - stamp <= 15:
        raise ValueError("failed or stale Kraken response")
    return stamp


def margins(rows):
    levels = sorted((float(r["numNonContractUnits"]), float(r["initialMargin"]),
                     float(r["maintenanceMargin"])) for r in rows)
    if not levels or levels[0][0] != 0:
        raise ValueError("missing base tier")
    prev, im, mm = -1, 0, 0
    for boundary, initial, maintenance in levels:
        if not (prev < boundary < math.inf and 0 < maintenance <= initial <= 1
                and initial >= im and maintenance >= mm):
            raise ValueError("bad margin schedule")
        prev, im, mm = boundary, initial, maintenance
    return levels


def catalogue(payload, now):
    check_response(payload, now)
    valid, rejected = {}, {}
    for row in payload["instruments"]:
        m = row.get("symbol") if isinstance(row, dict) else None
        if not isinstance(m, str) or not SYMBOL.fullmatch(m):
            continue
        if m in valid or m in rejected:
            valid.pop(m, None)
            rejected[m] = "duplicate contract"
            continue
        if (row.get("type") != "flexible_futures" or row.get("quote") != "USD"
                or row.get("contractSize") != 1):
            rejected[m] = "unsupported contract"
            continue
        labels = str(row.get("category")) + " " + str(row.get("tags"))
        crypto = row.get("tradfi") is False or (
            "tradfi" not in row and re.search(
                r"layer [12]|crypto|defi|meme|blockchain|stablecoin|web3|depin", labels, re.I))
        if (not crypto or re.search(
                r"tradfi|stock|equit|commodit|forex|\bfx\b|xstock|indices|metal",
                labels, re.I)):
            rejected[m] = "non-crypto or unclassified"
            continue
        if row.get("tradeable") is not True or any(row.get(k) for k in
                ("suspended", "postOnly", "isExpired")):
            rejected[m] = "inactive or post-only"
            continue
        try:
            precision = row["contractValueTradePrecision"]
            tick, cap = float(row["tickSize"]), float(row["maxPositionSize"])
            if (type(precision) is not int or not -12 <= precision <= 12
                    or not 0 < tick < math.inf or not 0 < cap < math.inf):
                raise ValueError("invalid size")
            if row.get("openingDate") and timestamp(row["openingDate"]) > now:
                rejected[m] = "not opened"
                continue
            tiers = margins(row["marginLevels"])
            if row.get("retailMarginLevels"):
                retail = margins(row["retailMarginLevels"])
                # Use the stricter requirement at every threshold.
                tiers = [(x, *[max(t[j] for t in tiers + retail if t[0] <= x)
                               for j in (1, 2)])
                         for x in sorted({t[0] for t in tiers + retail})]
            valid[m] = dict(precision=precision, tick=tick, max_size=cap, tiers=tiers)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            rejected[m] = "missing or invalid contract specifications"
    if not (valid or rejected):
        raise ValueError("empty perpetual catalogue")
    return valid, rejected


def screen(specs, rejected, book, bars, now, quote_errors=None):
    """Rank research attention. Scores are not forecasts or position sizes."""
    excluded = dict(rejected)
    ranking, eligible, warm = [], {}, []
    for m in specs:
        q = book.get(m)
        if not q or not q.valid(now):
            excluded[m] = (quote_errors or {}).get(m, "no fresh executable quote")
            continue
        spread = (q.ask-q.bid) / ((q.ask+q.bid)/2) * 10000
        depth = min(q.bid*q.bid_size, q.ask*q.ask_size)
        volume = q.volume_usd
        if not all(math.isfinite(v) for v in (spread, depth, volume)):
            excluded[m] = "invalid liquidity"
            continue
        h = bars.get(m)
        vol = None
        if h and h[-1].t + 3600 == int(now)//3600*3600:
            vol = sum((b.h-b.l)/b.c for b in h[-24:])/24 * 100
        reason = ""
        if volume < MIN_VOLUME_USD:
            reason = "low 24h USD volume"
        elif depth < MIN_DEPTH_USD:
            reason = "thin displayed depth"
        elif spread > MAX_SPREAD_BPS:
            reason = "wide spread"
        elif vol is None:
            reason = "waiting for completed candles"
        elif not 0.05 <= vol <= 15:
            reason = "hourly volatility outside research range"
        if reason:
            excluded[m] = reason
        score = (math.log1p(max(volume, 0))*math.log1p(depth) /
                 (1+spread) * (1+min(vol or 0, 5)))
        ranking.append(dict(market=m, score=round(score, 4), spread_bps=spread,
                            depth_usd=depth, volume_usd=volume, volatility_pct=vol,
                            eligible=not reason, reason=reason, funding_usd=q.rate,
                            open_interest=q.open_interest))
    ranking.sort(key=lambda r: (not r["eligible"], -r["score"], r["market"]))
    for r in ranking:
        m = r["market"]
        if r["eligible"]:
            eligible[m] = specs[m]
        elif r["reason"] == "waiting for completed candles":
            warm.append(m)
    return eligible, warm, dict(discovered=len(specs)+len(rejected),
                                 monitored=len(ranking), eligible=len(eligible),
                                 excluded=excluded, ranking=ranking)


class Warmup:
    """One paced worker keeps candle and funding requests off the quote loop."""
    def __init__(self, fetch):
        self.fetch = fetch
        self.lock = Condition()
        self.pending, self.ready, self.retry, self.errors = {}, {}, {}, {}
        self.active = None
        Thread(target=self.run, daemon=True, name="Kraken context").start()

    def submit(self, jobs):
        with self.lock:
            wanted = set(jobs)
            self.pending = {k: None for k in self.pending if k in wanted}
            for k in jobs:  # retain FIFO order across re-ranking
                if k != self.active and k not in self.ready and self.retry.get(k, 0) <= time.monotonic():
                    self.pending[k] = None
            self.lock.notify()

    def drain(self):
        with self.lock:
            ready, self.ready = self.ready, {}
            return ready, dict(self.errors)

    def run(self):
        while True:
            with self.lock:
                self.lock.wait_for(lambda: self.pending)
                k = self.active = next(iter(self.pending))
                del self.pending[k]
            delay = 1.1
            try:
                data = self.fetch(*k)
                with self.lock:
                    self.ready[k] = data
                    self.errors.pop(":".join(k), None)
                    self.retry.pop(k, None)
            except Exception as exc:
                if getattr(exc, "code", None) == 429:
                    delay = 60
                with self.lock:
                    self.errors[":".join(k)] = type(exc).__name__
                    self.retry[k] = time.monotonic()+120
            finally:
                with self.lock:
                    self.active = None
            time.sleep(delay)
