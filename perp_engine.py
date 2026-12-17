"""Independent long-horizon perpetual paper research, public GET requests only."""
from dataclasses import dataclass
from perp_universe import SYMBOL, Warmup, catalogue, check_response, screen, timestamp
import json
import math
from pathlib import Path
import sqlite3
from statistics import mean
import time
from urllib.request import urlopen

from historical_research import Bar, HOUR, contiguous
from perp_risk import executable, proposal, tier
from perp_learning import evidence, summary
import perp_dislocation as dislocation

BASE = "https://futures.kraken.com"
HYPOTHESES = {
    "basis-unwind": 4,
    "leader-response": 2,
    "persistent-trend": 12,       # extended directional pressure
    "compressed-range-break": 24, # release of volatility compression
    "failed-range-break": 12,     # rejection of an extreme
    "relative-rotation": 24,      # excess return vs BTC
    "volume-exhaustion": 48,      # high-volume extreme reversal
}
LEGACY_FEE = .004
FEE = .0005  # public Tier 1 Kraken crypto futures taker assumption, see kraken.com/gb/pro/fees
SLIP = .001
START = 500.
POSITION_FRACTION = .05  # maximum isolated margin per probe
MAINTENANCE = .05  # conservative modeled threshold, not venue liquidation rules
STOP = .05
MAX_ENTRY_COST = .012
MAX_AGE = 90
LOOKBACK = 72
POLL_SECONDS = 5
FX_MAX_AGE = 60


def get(url):
    with urlopen(url, timeout=15) as r:
        return json.load(r)


def finite(*values):
    return all(math.isfinite(v) for v in values)


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    rate: float  # USD per base unit per hour, observed public rate
    time: float  # exchange's last trade time; separate snapshot time in coverage
    mark: float | None = None
    volume_usd: float = 0.
    open_interest: float | None = None
    index_price: float | None = None

    def valid(self, now):
        return (finite(self.bid, self.ask, self.bid_size, self.ask_size, self.rate, self.time)
                and 0 < self.bid <= self.ask and min(self.bid_size, self.ask_size) > 0
                and -2 <= now-self.time <= MAX_AGE)


def quotes(payload, now, errors=None):
    stamp = check_response(payload, now)
    result, seen = {}, set()
    if errors is None:
        errors = {}
    for row in payload["tickers"]:
        m = row.get("symbol") if isinstance(row, dict) else None
        if not isinstance(m, str) or not SYMBOL.fullmatch(m):
            continue
        if m in seen:
            result.pop(m, None)
            errors[m] = "duplicate ticker"
            continue
        seen.add(m)
        if row.get("tag") != "perpetual" or row.get("suspended") or row.get("postOnly"):
            errors[m] = "inactive or post-only ticker"
            continue
        try:
            q = Quote(*(float(row[k]) for k in ("bid", "ask", "bidSize", "askSize", "fundingRate")),
                      timestamp(row["lastTime"]), float(row["markPrice"]),
                      float(row.get("volumeQuote") or 0),
                      *(float(row[k]) if row.get(k) is not None else None
                        for k in ("openInterest", "indexPrice")))
            if (q.valid(now) and q.time <= stamp+2 and 0 < q.mark < math.inf
                    and all(x is None or 0 <= x < math.inf for x in
                            (q.volume_usd, q.open_interest, q.index_price))):
                result[m] = q
            else:
                errors[m] = "stale or invalid price, size or mark"
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            errors[m] = "missing or invalid ticker fields"
    return result


def candles(payload, now):
    out = []
    for row in payload["candles"]:
        b = Bar(int(row["time"])//1000, *(float(row[k]) for k in ("open", "high", "low", "close", "volume")))
        if b.t+HOUR > now:
            continue
        if b.t%HOUR or not finite(b.o,b.h,b.l,b.c,b.v) or not (0 < b.l <= min(b.o,b.c) <= max(b.o,b.c) <= b.h) or b.v<0:
            raise ValueError("invalid candle")
        out.append(b)
    out = out[-LOOKBACK:]
    if len(out)!=LOOKBACK or not contiguous(out) or out[-1].t+HOUR != int(now)//HOUR*HOUR:
        raise ValueError("missing or stale completed hourly candles")
    return out


def signals(h, btc=None, *, mid=None, btc_mid=None, observed_range=None):
    """Hourly closed context plus real, forward-observed midpoint triggers.

    Completed prior-hour volume is context, not a claim of live volume.
    No synthetic candle high/low or volume is constructed.
    """
    if len(h)!=LOOKBACK or not contiguous(h) or mid is None or not finite(mid) or mid<=0:
        return {}
    b=h[-1]
    r=mid/h[-24].c-1; recent=mid/h[-6].c-1
    hi=max(x.h for x in h[-24:]); lo=min(x.l for x in h[-24:])
    avgvol=mean(x.v for x in h[-25:-1])
    v=b.v/avgvol if avgvol>0 else 0
    ranges=[(x.h-x.l)/x.c for x in h]
    result={}
    # Prior-hour participation plus live continuation or break.
    if r>.025 and recent>.008 and v>=1: result["persistent-trend"]=1
    elif r<-.025 and recent<-.008 and v>=1: result["persistent-trend"]=-1
    if mean(ranges[-6:])<.75*mean(ranges[-30:-6]):
        if mid>hi: result["compressed-range-break"]=1
        elif mid<lo: result["compressed-range-break"]=-1
    # Only actually observed extrema since the current hour began.
    if observed_range and observed_range[2]>=2:
        low,high,_=observed_range
        if low<lo and mid>lo and r<0: result["failed-range-break"]=1
        elif high>hi and mid<hi and r>0: result["failed-range-break"]=-1
    if (btc and len(btc)==LOOKBACK and btc[-1].t==b.t and contiguous(btc)
            and btc_mid is not None and finite(btc_mid) and btc_mid>0):
        excess=r-(btc_mid/btc[-24].c-1)
        if excess>.025 and r>.01 and recent>0: result["relative-rotation"]=1
        elif excess<-.025 and r<-.01 and recent<0: result["relative-rotation"]=-1
    # Closed high-volume rejection followed by live price confirmation.
    prior_r=b.c/h[-25].c-1
    if v>=2 and prior_r<-.035 and b.l<b.o*.98 and b.c>b.l*1.015 and mid>b.c:
        result["volume-exhaustion"]=1
    elif v>=2 and prior_r>.035 and b.h>b.o*1.02 and b.c<b.h*.985 and mid<b.c:
        result["volume-exhaustion"]=-1
    return result


def execution(q, side):
    return q.ask*(1+SLIP) if side==1 else q.bid*(1-SLIP)


def funding_usd(position, end, rates):
    """Estimated prorated funding using observed hourly USD/unit rates.
    Missing hours are unknown, never zero-filled. Positive rates pay shorts."""
    t=position["opened"]; value=0.
    while t<end:
        hour=int(t)//HOUR*HOUR
        stop=min(end,hour+HOUR)
        if hour not in rates or not finite(rates[hour]): return None
        value-=position["side"]*position["quantity"]*rates[hour]*(stop-t)/HOUR
        t=stop
    return value


def close_value(p, q, now, fx, rates):
    funding=funding_usd(p,now,rates)
    if funding is None: return None
    exit_price=executable(q,-p["side"],p.get("slip_rate",SLIP),p.get("tick"))
    gross=p["side"]*p["quantity"]*(exit_price-p["entry"])/fx
    exit_fee=p["quantity"]*exit_price*p.get("fee_rate",LEGACY_FEE)/fx
    return dict(exit=exit_price,gross=gross,fees=p["entry_fee"]+exit_fee,
                funding=funding/fx,net=gross+funding/fx-p["entry_fee"]-exit_fee)


class Research:
    def __init__(self,root,mode="forward"):
        if mode not in ("forward","synthetic"): raise ValueError("unknown mode")
        self.root=Path(root);self.mode=mode
        self.db=sqlite3.connect(self.root/f"perp-{mode}.sqlite")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.observed_ranges={}
        self.scan_count=0
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY,market TEXT,hypothesis TEXT,balance REAL,last_bar INTEGER DEFAULT 0,position TEXT,entries INTEGER DEFAULT 0,leverage INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS fills(id INTEGER PRIMARY KEY,account TEXT,data TEXT);
        CREATE TABLE IF NOT EXISTS funding(market TEXT,hour INTEGER,rate REAL,PRIMARY KEY(market,hour));
        """)
        # Additive migration: old database and fills remain intact. Old last_bar
        # is not an entry lock because it was written even on rejected signals.
        columns={row[1] for row in self.db.execute("PRAGMA table_info(accounts)")}
        for name,decl in (("needs_reset","INTEGER DEFAULT 0"),("entry_bucket","INTEGER DEFAULT -1"),("last_evaluated","REAL DEFAULT 0"),("entry_status","TEXT DEFAULT 'waiting for fresh scan'")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE accounts ADD COLUMN {name} {decl}")
        dislocation.initialise(self.db)
        self.db.execute("""CREATE TABLE IF NOT EXISTS coverage_log(
            received REAL PRIMARY KEY, exchange REAL, discovered INTEGER, monitored INTEGER,
            eligible INTEGER, trading INTEGER, evaluated INTEGER, errors TEXT)""")
        self.ticker_at=self.db.execute("SELECT max(exchange) FROM coverage_log").fetchone()[0] or 0


    def provision(self, specs):
        # Zero is a policy marker, never the leverage of an open position.
        self.db.executemany(
            "INSERT OR IGNORE INTO accounts(id,market,hypothesis,balance,leverage) VALUES(?,?,?,?,0)",
            ((f"{m}:{name}:adaptive",m,name,START) for m in sorted(specs)
             for name in HYPOTHESES if m!=dislocation.REFERENCE or
             name not in ("leader-response","relative-rotation")))

    def step(self, now, book, bars, fx, specs, rates):
        if not finite(fx) or fx<=0: raise ValueError("missing FX")
        if not finite(now): raise ValueError("invalid receipt time")
        last=self.db.execute("SELECT stamp FROM scan_v2 WHERE id=1").fetchone()
        if getattr(self,"coverage",{}).get("ticker_at") is not None:
            latest=self.db.execute("SELECT exchange FROM coverage_log ORDER BY received DESC LIMIT 1").fetchone()
            if latest and latest[0] is not None and self.coverage["ticker_at"]<=latest[0]:
                raise ValueError("duplicate exchange snapshot")
        if last and now<=last[0]:
            raise ValueError("duplicate or out-of-order scan")
        if hasattr(self,"news"):
            try: self.news.observe(now,book)
            except Exception as exc: self.news.error=type(exc).__name__
        bucket=int(now)//HOUR
        self.scan_count+=1
        for m,q in book.items():
            if not q.valid(now): continue
            mid=(q.bid+q.ask)/2
            prev=self.observed_ranges.get(m)
            if not prev or prev[0]!=bucket or now-prev[4]>MAX_AGE:
                self.observed_ranges[m]=(bucket,mid,mid,1,now)
            else:
                self.observed_ranges[m]=(bucket,min(prev[1],mid),max(prev[2],mid),prev[3]+1,now)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO scan_v2 VALUES(1,?)",(now,))
            self.provision(specs)
            self.extra_signals,self.extra_evidence=dislocation.observe(self.db,now,book)
            computed={}
            for m,series in rates.items():
                self.db.executemany("INSERT OR REPLACE INTO funding VALUES(?,?,?)",[(m,t,r) for t,r in series.items() if t<=now and finite(r)])
            for m,q in book.items():
                if q.valid(now): self.db.execute("INSERT OR REPLACE INTO funding VALUES(?,?,?)",(m,int(now)//HOUR*HOUR,q.rate))
            for a in self.db.execute("SELECT * FROM accounts ORDER BY id").fetchall():
                m=a["market"]; q=book.get(m)
                if not q or not q.valid(now):
                    self.db.execute("UPDATE accounts SET entry_status=? WHERE id=?",
                                    ("no fresh quote",a["id"]))
                    continue
                p=json.loads(a["position"]) if a["position"] else None
                if p:
                    age=now-p["opened"]
                    if age<0: continue
                    ledger=dict(self.db.execute("SELECT hour,rate FROM funding WHERE market=?",(m,)))
                    value=close_value(p,q,now,fx,ledger)
                    side=p["side"]
                    mid=(q.bid+q.ask)/2
                    mark=getattr(q,"mark",None) or mid
                    executable_side=q.bid if side==1 else q.ask
                    reason=p.get("pending_exit")
                    if not reason:
                        if "stop_price" in p:
                            if side*(executable_side-p["stop_price"])<=0: reason="thesis stop"
                            elif side*(executable_side-p["target_price"])>=0: reason="target"
                        elif side*(mid/p["entry"]-1)<=-STOP:
                            reason="emergency 5% adverse move"
                        if not reason and age>=p["hold_hours"]*HOUR: reason="scheduled horizon"
                    if value is not None:
                        if "tiers" in p:
                            usd=p["quantity"]*mark
                            maintenance=usd*tier(p["tiers"],usd)[1]
                            equity=(p["margin_gbp"]-p["entry_fee"])*p["entry_fx"]
                            equity+=side*p["quantity"]*(mark-p["entry"])+value["funding"]*fx
                            breach=equity<=maintenance
                        else:
                            breach=p["margin_gbp"]+value["net"]<=p["quantity"]*value["exit"]/fx*MAINTENANCE
                        if breach: reason="modeled margin breach"
                    if not reason: continue
                    if value is None or (q.bid_size if side==1 else q.ask_size)<p["quantity"]:
                        # Persist exit intent even if price later recovers. No fictitious fills.
                        p["pending_exit"]=reason
                        wait="funding" if value is None else "depth"
                        self.db.execute("UPDATE accounts SET position=?,entry_status=? WHERE id=?",
                                        (json.dumps(p,allow_nan=False),"exit waiting for "+wait,a["id"]))
                        continue
                    if reason=="modeled margin breach" and "tiers" in p:
                        # Kraken Multi-M full liquidation model. No partial liquidations.
                        penalty=.5*min(t[2] for t in p["tiers"])*mark*p["quantity"]/fx
                        value["liquidation_fee"]=penalty
                        value["fees"]+=penalty
                        value["net"]-=penalty
                    fill={**p,**value,"closed":now,"hold_seconds":age,"reason":reason,
                          "thesis_correct":value["net"]>0 and reason not in ("thesis stop","modeled margin breach") if "thesis" in p else None}
                    self.db.execute("INSERT INTO fills(account,data) VALUES(?,?)",(a["id"],json.dumps(fill,allow_nan=False)))
                    self.db.execute("UPDATE accounts SET balance=balance+?,position=NULL,last_bar=?,entry_bucket=?,needs_reset=1,entry_status=? WHERE id=?",
                                    (value["net"],bucket*HOUR-HOUR,bucket,"closed; waiting for signal reset",a["id"]))
                    continue
                if a["leverage"]!=0: continue
                h=bars.get(m)
                if not h or len(h)!=LOOKBACK or not contiguous(h) or m not in specs or h[-1].t+HOUR!=bucket*HOUR:
                    self.db.execute("UPDATE accounts SET entry_status=? WHERE id=?",("waiting for eligible market and fresh hourly context",a["id"]))
                    continue
                def status(message):
                    self.db.execute("UPDATE accounts SET last_bar=?,last_evaluated=?,entry_status=? WHERE id=?",
                                    (h[-1].t,now,message,a["id"]))
                benchmark=book.get("PF_XBTUSD")
                btc_mid=(benchmark.bid+benchmark.ask)/2 if benchmark and benchmark.valid(now) and m!="PF_XBTUSD" else None
                observed=self.observed_ranges.get(m)
                name=a["hypothesis"]
                if name=="relative-rotation":
                    ref=bars.get(dislocation.REFERENCE)
                    if not btc_mid or not ref or len(ref)!=LOOKBACK or ref[-1].t!=h[-1].t or not contiguous(ref):
                        status("waiting for fresh Bitcoin context");continue
                if m not in computed:
                    computed[m]=signals(h,bars.get("PF_XBTUSD") if btc_mid else None,
                             mid=(q.bid+q.ask)/2,btc_mid=btc_mid,
                             observed_range=observed[1:4] if observed else None)
                side=computed[m].get(name)
                side=side or self.extra_signals.get(m,{}).get(name)
                if not side:
                    if a["needs_reset"] and (name!="relative-rotation" or btc_mid):
                        self.db.execute("UPDATE accounts SET needs_reset=0 WHERE id=?",(a["id"],))
                    status("scanning — no matching signal");continue
                if a["needs_reset"]:
                    status("waiting for previous signal to clear");continue
                spec=specs[m]
                if self.mode=="synthetic" and isinstance(spec,int):
                    spec=dict(precision=spec,tick=0.,max_size=1e9,tiers=[(0,.05,.025)])
                if not isinstance(spec,dict):
                    status("missing margin specification");continue
                learning=evidence(self.db,name,side,now,market=m,fee_rate=FEE)
                extra=dict(self.extra_evidence.get((m,name),{}))
                if name=="relative-rotation" and btc_mid:
                    extra["benchmark_move"]=btc_mid/bars["PF_XBTUSD"][-24].c-1
                if name in ("failed-range-break","compressed-range-break"):
                    extra.update(prior_low=min(x.l for x in h[-24:]),prior_high=max(x.h for x in h[-24:]),
                                 observed_range=observed[1:4] if observed else None)
                p,message=proposal(a,q,h,spec,now,fx,side,HYPOTHESES[name],learning,extra,
                                   fee=FEE,slip=SLIP,max_cost=MAX_ENTRY_COST,margin_cap=POSITION_FRACTION)
                status(message)
                if p:
                    self.db.execute("INSERT INTO decisions_v2 VALUES(?,?,?)",
                                    (a["id"],now,json.dumps(p,allow_nan=False)))
                    self.db.execute("UPDATE accounts SET position=?,entries=entries+1,entry_bucket=? WHERE id=?",
                                    (json.dumps(p,allow_nan=False),bucket,a["id"]))
            c=getattr(self,"coverage",{})
            if c:
                trading=self.db.execute("SELECT count(DISTINCT market) FROM accounts WHERE position IS NOT NULL").fetchone()[0]
                self.db.execute("INSERT INTO coverage_log VALUES(?,?,?,?,?,?,?,?)",
                                (now,c.get("ticker_at"),c["discovered"],c["monitored"],c["eligible"],
                                 trading,len(computed),json.dumps(c.get("feed_errors",{}))))
                self.db.execute("DELETE FROM coverage_log WHERE received<?",(now-30*86400,))
        return self.report(now,book,fx,bars)

    def report(self,now,book,fx,bars,error=""):
        accounts=[dict(a) for a in self.db.execute("SELECT * FROM accounts ORDER BY id")]
        active_accounts=[a for a in accounts if a["leverage"]==0]
        positions=[]
        for a in accounts:
            if not a["position"]: continue
            p=json.loads(a["position"]);q=book.get(a["market"])
            ledger=dict(self.db.execute("SELECT hour,rate FROM funding WHERE market=?",(a["market"],)).fetchall())
            values=close_value(p,q,now,fx,ledger) if q and q.valid(now) and fx>0 else None
            positions.append({**p,"unrealized":values["net"] if values else None,"age_hours":(now-p["opened"])/HOUR})
        fills=[json.loads(a[0]) for a in self.db.execute("SELECT data FROM fills ORDER BY id DESC")]
        result=dict(mode="public_perpetual_forward_paper" if self.mode=="forward" else "synthetic",
                    updated=now,error=error,markets=list(book),candle_markets=list(bars),
                    scan_count=self.scan_count,scan_interval_seconds=POLL_SECONDS,
                    hypotheses=HYPOTHESES,accounts=len(active_accounts),distinct_hypotheses=len(HYPOTHESES),
                    retired_accounts=len(accounts)-len(active_accounts),
                    active=sum(a["entries"]>0 for a in active_accounts),positions=positions,
                    closed=len(fills),wins=sum(f["net"]>0 for f in fills),
                    realized=sum(f["net"] for f in fills),fees=sum(f["fees"] for f in fills),
                    funding=sum(f["funding"] for f in fills),recent_fills=fills[:200],main_balance=START,
                    account_status=[{k:a[k] for k in ("id","market","hypothesis","balance","entries","last_bar","leverage","last_evaluated","entry_status")} for a in accounts if a["leverage"]==0 or a["position"]],
                    main_usd=START,learning=summary(self.db,now),
                    news=self.news.report(now) if hasattr(self,"news") else dict(status="Unavailable"),
                    coverage=dict({} if error else getattr(self,"coverage",{}),
                                  trading=len({p["market"] for p in positions})))
        path=self.root/f"perp-{self.mode}-report.json"; tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,allow_nan=False));tmp.replace(path)
        return result


def get_specs():
    payload = get(BASE+"/derivatives/api/v3/instruments")
    return catalogue(payload, time.time())


def fetch_context(kind, market):
    if not SYMBOL.fullmatch(market):
        raise ValueError("invalid market")
    if kind == "candles":
        p = get(BASE+"/api/charts/v1/trade/"+market+"/1h?from="+str(int(time.time())-80*HOUR))
        return candles(p, time.time())
    p = get(BASE+"/derivatives/api/v3/historical-funding-rates?symbol="+market)
    if p.get("result") != "success":
        raise ValueError("funding unavailable")
    return {int(timestamp(x["timestamp"])): float(x["fundingRate"]) for x in p["rates"]}


def missing_rates(engine, now):
    # Historical recovery is just for missed completed funding hours on open trades.
    end = int(now)//HOUR*HOUR
    starts = {}
    for m, raw in engine.db.execute("SELECT market,position FROM accounts WHERE position IS NOT NULL"):
        starts[m] = min(starts.get(m, end), int(json.loads(raw)["opened"])//HOUR*HOUR)
    for m, start in starts.items():
        if start >= end:
            continue
        found = engine.db.execute(
            "SELECT count(*) FROM funding WHERE market=? AND hour>=? AND hour<? AND hour%3600=0",
            (m, start, end)).fetchone()[0]
        if found < (end-start)//HOUR:
            yield m, start, end


def cycle(engine, bars, specs, refresh, fx_cache=None):
    if refresh:
        try:
            contracts, rejected = get_specs()
            specs.clear()
            specs.update(contracts)
            engine.rejected = rejected
            engine.catalog_at = time.time()
            engine.catalog_error = ""
        except Exception as exc:
            # Preserve the exit path on discovery failure. Block all new entries.
            engine.catalog_error = type(exc).__name__
    if fx_cache is None:
        fx_cache = {}
    if not fx_cache or time.monotonic()-fx_cache.get("at", -1e10) >= FX_MAX_AGE:
        fxrows = get("https://api.kraken.com/0/public/Ticker?pair=GBPUSD")
        if fxrows.get("error"):
            raise ValueError("FX feed error")
        row = next(iter(fxrows["result"].values()))
        ask, bid = float(row["a"][0]), float(row["b"][0])
        if not 0 < bid <= ask < math.inf:
            raise ValueError("invalid FX")
        fx_cache.update(value=(ask+bid)/2, at=time.monotonic())
    payload = get(BASE+"/derivatives/api/v3/tickers")
    now = time.time()
    errors = {}
    book = quotes(payload, now, errors)
    stamp = timestamp(payload["serverTime"])
    if stamp <= getattr(engine, "ticker_at", 0):
        raise ValueError("duplicate or out-of-order ticker snapshot")
    engine.ticker_at = stamp
    if not hasattr(engine, "worker"):
        engine.worker = Warmup(fetch_context)
        engine.retry_rates = {}
    ready, failures = engine.worker.drain()
    rates, jobs = {}, []
    for m, start, end in missing_rates(engine, now):
        key = ("funding", m)
        if key in ready:
            present = {r[0] for r in engine.db.execute("SELECT hour FROM funding WHERE market=?", (m,))}
            rates[m] = {t: r for t, r in ready[key].items()
                        if start <= t < end and t%HOUR == 0 and t not in present and finite(r)}
            engine.retry_rates[m] = now+300
        elif now >= engine.retry_rates.get(m, 0):
            jobs.append(key)
        if not rates.get(m):
            failures["funding:"+m] = "missing completed funding hours"
    for (kind, m), data in ready.items():
        if kind == "candles" and m in specs:
            bars[m] = data
    for m in list(bars):
        if m not in specs or bars[m][-1].t+HOUR != int(now)//HOUR*HOUR:
            del bars[m]
    rejected = dict(getattr(engine, "rejected", {}))
    usable = specs
    if getattr(engine, "catalog_error", "") or now-getattr(engine, "catalog_at", 0) > 360:
        failures["catalogue"] = getattr(engine, "catalog_error", "") or "expired"
        rejected.update(dict.fromkeys(specs, "catalogue unavailable"))
        usable = {}
    eligible, warm, coverage = screen(usable, rejected, book, bars, now, errors)
    if "PF_XBTUSD" in warm:
        jobs.append(("candles", "PF_XBTUSD"))
    jobs.extend(("candles", m) for m in warm)
    engine.worker.submit(jobs)
    engine.coverage = dict(coverage, ticker_at=stamp, catalog_at=getattr(engine, "catalog_at", None),
                           feed_errors=failures)
    return engine.step(now, book, bars, fx_cache["value"], eligible, rates)


def run(root):
    import perp_news
    engine = Research(root)
    engine.news = perp_news.start(root)
    bars, specs, fx_cache = {}, {}, {}
    next_refresh = 0
    print("PERP | Kraken dynamic universe | nominal 5s snapshots | paper only", flush=True)
    while True:
        try:
            refresh = time.monotonic() >= next_refresh
            if refresh:
                next_refresh = time.monotonic()+60
            report = cycle(engine, bars, specs, refresh, fx_cache)
            if refresh and not engine.catalog_error:
                next_refresh = time.monotonic()+300
            print("PERP research", engine.coverage["monitored"], "monitored",
                  engine.coverage["eligible"], "market-ready", len(report["positions"]), "open",
                  report["closed"], "closed", round(report["realized"], 2), "GBP", flush=True)
        except Exception as exc:
            engine.report(time.time(), {}, 0, {}, str(exc)[:200])
            print("Perp feed error", type(exc).__name__, str(exc)[:200], flush=True)
            time.sleep(60 if getattr(exc, "code", None) == 429 else 30)
            continue
        time.sleep(POLL_SECONDS)
