"""Independent long-horizon perpetual paper research, public GET requests only."""
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
from statistics import mean
import time
from urllib.request import urlopen

from historical_research import Bar, HOUR, contiguous

BASE = "https://futures.kraken.com"
MARKETS = ("PF_XBTUSD", "PF_ETHUSD", "PF_SOLUSD", "PF_XRPUSD", "PF_ADAUSD", "PF_DOGEUSD")
HYPOTHESES = {
    "persistent-trend": 12,       # extended directional pressure
    "compressed-range-break": 24, # release of volatility compression
    "failed-range-break": 12,     # rejection of an extreme
    "relative-rotation": 24,      # excess return vs BTC
    "volume-exhaustion": 48,      # high-volume extreme reversal
}
FEE = .004  # deliberately retain conservative previous assumption, not exchange fee quote
SLIP = .001
START = 500.
POSITION_FRACTION = .10
LEVERAGES = (5,)  # active paper cohort; older 1x positions settle without new entries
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


def timestamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def finite(*values):
    return all(math.isfinite(v) for v in values)


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    rate: float  # USD per base unit per hour, observed public rate
    time: float

    def valid(self, now):
        return (finite(self.bid, self.ask, self.bid_size, self.ask_size, self.rate, self.time)
                and 0 < self.bid <= self.ask and min(self.bid_size, self.ask_size) > 0
                and -2 <= now-self.time <= MAX_AGE)


def quotes(payload, now, markets=None):
    if payload.get("result") != "success" or abs(now-timestamp(payload["serverTime"])) > MAX_AGE:
        raise ValueError("stale perpetual ticker response")
    result = {}
    for row in payload["tickers"]:
        m = row["symbol"]
        if (markets is not None and m not in markets) or row.get("tag") != "perpetual" or row.get("suspended") is not False or row.get("postOnly") is True:
            continue
        try:
            q = Quote(*(float(row[k]) for k in ("bid", "ask", "bidSize", "askSize", "fundingRate")),
                      timestamp(row["lastTime"]))
            if q.valid(now):
                result[m] = q
        except (KeyError, ValueError, TypeError):
            continue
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
    exit_price=execution(q,-p["side"])
    gross=p["side"]*p["quantity"]*(exit_price-p["entry"])/fx
    exit_fee=p["quantity"]*exit_price*FEE/fx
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
        for name,decl in (("entry_bucket","INTEGER DEFAULT -1"),("last_evaluated","REAL DEFAULT 0"),("entry_status","TEXT DEFAULT 'waiting for fresh scan'")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE accounts ADD COLUMN {name} {decl}")
        with self.db:
            # Existing executions also reserve their entry/close hour on restart.
            for row in self.db.execute("SELECT account,data FROM fills"):
                f=json.loads(row["data"])
                self.db.execute("UPDATE accounts SET entry_bucket=max(entry_bucket,?) WHERE id=?",(int(f["closed"])//HOUR,row["account"]))
            if self.mode == "synthetic":
                self.ensure_accounts(MARKETS)

    def ensure_accounts(self, markets):
        with self.db:
            for m in sorted(markets):
                for name in HYPOTHESES:
                    if m==MARKETS[0] and name=="relative-rotation": continue
                    for leverage in LEVERAGES:
                        self.db.execute("INSERT OR IGNORE INTO accounts(id,market,hypothesis,balance,leverage) VALUES(?,?,?,?,?)",(f"{m}:{name}:{leverage}x",m,name,START,leverage))

    def step(self, now, book, bars, fx, specs, rates):
        if not finite(fx) or fx<=0: raise ValueError("missing FX")
        bucket=int(now)//HOUR
        self.scan_count+=1
        self.eligible_markets = set(specs)
        self.ensure_accounts(specs)
        for m,q in book.items():
            if not q.valid(now): continue
            mid=(q.bid+q.ask)/2
            prev=self.observed_ranges.get(m)
            if not prev or prev[0]!=bucket or now-prev[4]>MAX_AGE:
                self.observed_ranges[m]=(bucket,mid,mid,1,now)
            else:
                self.observed_ranges[m]=(bucket,min(prev[1],mid),max(prev[2],mid),prev[3]+1,now)
        with self.db:
            for m,series in rates.items():
                self.db.executemany("INSERT OR REPLACE INTO funding VALUES(?,?,?)",[(m,t,r) for t,r in series.items() if t<=now and finite(r)])
            for m,q in book.items():
                if q.valid(now): self.db.execute("INSERT OR REPLACE INTO funding VALUES(?,?,?)",(m,int(now)//HOUR*HOUR,q.rate))
            for a in self.db.execute("SELECT * FROM accounts ORDER BY id").fetchall():
                m=a["market"]; q=book.get(m)
                if not q or not q.valid(now): continue
                p=json.loads(a["position"]) if a["position"] else None
                if p:
                    age=now-p["opened"]
                    mid=(q.bid+q.ask)/2
                    adverse=p["side"]*(mid/p["entry"]-1)<=-STOP
                    ledger=dict(self.db.execute("SELECT hour,rate FROM funding WHERE market=?",(m,)).fetchall())
                    value=close_value(p,q,now,fx,ledger)
                    if value is None: continue
                    # Model isolated margin stress using observed executable quote,
                    # never invent an exchange liquidation execution or price.
                    maintenance=p["quantity"]*value["exit"]/fx*MAINTENANCE
                    margin_breach=p["margin_gbp"]+value["net"]<=maintenance
                    if not adverse and not margin_breach and age<p["hold_hours"]*HOUR: continue
                    if (q.bid_size if p["side"]==1 else q.ask_size)<p["quantity"]: continue
                    fill={**p,**value,"closed":now,"hold_seconds":age,
                          "reason":"modeled margin breach" if margin_breach else "emergency 5% adverse move" if adverse else "scheduled horizon"}
                    self.db.execute("INSERT INTO fills(account,data) VALUES(?,?)",(a["id"],json.dumps(fill,allow_nan=False)))
                    self.db.execute("UPDATE accounts SET balance=balance+?,position=NULL,last_bar=?,entry_bucket=?,entry_status=? WHERE id=?",(value["net"],bucket*HOUR-HOUR,bucket,"closed; same-hour re-entry paused",a["id"]))
                    continue
                if a["leverage"] not in LEVERAGES: continue
                h=bars.get(m)
                if not h or len(h)!=LOOKBACK or not contiguous(h) or m not in specs or h[-1].t+HOUR!=bucket*HOUR:
                    self.db.execute("UPDATE accounts SET entry_status=? WHERE id=?",("waiting for fresh hourly context",a["id"]))
                    continue
                def status(message):
                    self.db.execute("UPDATE accounts SET last_bar=?,last_evaluated=?,entry_status=? WHERE id=?",
                                    (h[-1].t,now,message,a["id"]))
                if a["entry_bucket"]==bucket:
                    status("entry already used this hour");continue
                benchmark=book.get(MARKETS[0])
                btc_mid=(benchmark.bid+benchmark.ask)/2 if benchmark and benchmark.valid(now) and m!=MARKETS[0] else None
                observed=self.observed_ranges.get(m)
                side=signals(h,bars.get(MARKETS[0]) if m!=MARKETS[0] else None,
                             mid=(q.bid+q.ask)/2,btc_mid=btc_mid,
                             observed_range=observed[1:4] if observed else None).get(a["hypothesis"])
                if not side:
                    status("scanning — no matching signal");continue
                spread=(q.ask-q.bid)/((q.ask+q.bid)/2)
                if spread+2*(FEE+SLIP)>MAX_ENTRY_COST:
                    status("blocked by cost");continue
                if mean((b.h-b.l)/b.c for b in h[-24:])*math.sqrt(HYPOTHESES[a["hypothesis"]]) < .018:
                    status("blocked by volatility capacity");continue
                price=execution(q,side)
                precision=specs[m]
                qty=math.floor(max(0,a["balance"])*POSITION_FRACTION*a["leverage"]*fx/price*10**precision)/10**precision
                if qty<=0 or qty>(q.ask_size if side==1 else q.bid_size):
                    status("blocked by size/depth");continue
                p=dict(account=a["id"],market=m,hypothesis=a["hypothesis"],side=side,
                       direction="LONG" if side==1 else "SHORT",entry=price,quantity=qty,
                       notional_gbp=qty*price/fx,leverage=a["leverage"],margin_gbp=qty*price/fx/a["leverage"],
                       entry_fee=qty*price*FEE/fx,
                       opened=now,signal_bar=h[-1].t,hold_hours=HYPOTHESES[a["hypothesis"]])
                status("opened forward paper position")
                self.db.execute("UPDATE accounts SET position=?,entries=entries+1,entry_bucket=? WHERE id=?",(json.dumps(p),bucket,a["id"]))
        return self.report(now,book,fx,bars)

    def report(self,now,book,fx,bars,error=""):
        accounts=[dict(a) for a in self.db.execute("SELECT * FROM accounts ORDER BY id")]
        eligible = getattr(self, "eligible_markets", set())
        active_accounts=[a for a in accounts if a["leverage"] in LEVERAGES and (self.mode=="synthetic" or a["market"] in eligible)]
        positions=[]
        for a in accounts:
            if not a["position"]: continue
            p=json.loads(a["position"]);q=book.get(a["market"])
            ledger=dict(self.db.execute("SELECT hour,rate FROM funding WHERE market=?",(a["market"],)).fetchall())
            values=close_value(p,q,now,fx,ledger) if q and q.valid(now) and fx>0 else None
            positions.append({**p,"unrealized":values["net"] if values else None,"age_hours":(now-p["opened"])/HOUR})
        fills=[json.loads(a[0]) for a in self.db.execute("SELECT data FROM fills ORDER BY id DESC")]
        result=dict(mode="public_perpetual_forward_paper" if self.mode=="forward" else "synthetic",
                    updated=now,error=error,markets=sorted(book),candle_markets=sorted(bars),
                    eligible_markets=sorted(eligible), eligible_count=len(eligible),
                    quoted_eligible_count=len(eligible.intersection(book)),
                    ready_count=sum(m in book and m in bars and bars[m][-1].t+HOUR==int(now)//HOUR*HOUR for m in eligible),
                    missing_quotes=sorted(eligible.difference(book)),
                    scan_count=self.scan_count,scan_interval_seconds=POLL_SECONDS,
                    hypotheses=HYPOTHESES,accounts=len(active_accounts),distinct_hypotheses=len(HYPOTHESES),
                    retired_accounts=len(accounts)-len(active_accounts),
                    active=sum(a["entries"]>0 for a in active_accounts),positions=positions,
                    closed=len(fills),wins=sum(f["net"]>0 for f in fills),
                    realized=sum(f["net"] for f in fills),fees=sum(f["fees"] for f in fills),
                    funding=sum(f["funding"] for f in fills),recent_fills=fills[:200],main_balance=START,
                    account_status=[{k:a[k] for k in ("id","market","hypothesis","balance","entries","last_bar","leverage","last_evaluated","entry_status")} for a in accounts if a["leverage"] in LEVERAGES or a["position"]],
                    leverage_cohorts=[dict(leverage=l,accounts=sum(a["leverage"]==l for a in accounts),
                    closed=sum(f["leverage"]==l for f in fills),realized=sum(f["net"] for f in fills if f["leverage"]==l)) for l in LEVERAGES])
        path=self.root/f"perp-{self.mode}-report.json"; tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,allow_nan=False));tmp.replace(path)
        return result


def discover_specs(payload):
    """Only linear unit-size USD contracts supported by current P&L model."""
    if payload.get("result") != "success":
        raise ValueError("instrument discovery failed")
    result = {}
    for i in payload["instruments"]:
        try:
            symbol = i["symbol"]
            precision = int(i["contractValueTradePrecision"])
            if (symbol.startswith("PF_") and symbol.endswith("USD")
                    and symbol[3:-3].isalnum() and i.get("tradeable") is True
                    and not i.get("suspended") and i.get("type")=="flexible_futures"
                    and i.get("contractSize")==1 and i.get("quote")=="USD"
                    and 0 <= precision <= 12):
                result[symbol] = precision
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result


def get_specs():
    return discover_specs(get(BASE+"/derivatives/api/v3/instruments"))


def get_rates(market):
    p=get(BASE+"/derivatives/api/v3/historical-funding-rates?symbol="+market)
    if p.get("result")!="success": raise ValueError("funding unavailable")
    return {int(timestamp(x["timestamp"])):float(x["fundingRate"]) for x in p["rates"]}


def cycle(engine, bars, specs, refresh, fx_cache=None):
    if refresh:
        discovered=get_specs()
        specs.clear(); specs.update(discovered)
        for m in list(bars):
            if m not in specs: del bars[m]
    # Bounded round-robin context fetches: never block a scan on the entire universe.
    hour=int(time.time())//HOUR*HOUR
    pending=sorted(m for m in specs if m not in bars or bars[m][-1].t+HOUR!=hour)
    if pending:
        m=pending[getattr(engine,"context_cursor",0)%len(pending)]
        engine.context_cursor=getattr(engine,"context_cursor",0)+1
        try:
            p=get(BASE+"/api/charts/v1/trade/"+m+"/1h?from="+str(int(time.time())-80*HOUR))
            bars[m]=candles(p,time.time())
        except Exception as exc: print("Perp candle unavailable",m,type(exc).__name__,flush=True)
    if fx_cache is None: fx_cache={}
    if not fx_cache or time.monotonic()-fx_cache.get("at",-1e10)>=FX_MAX_AGE:
        fxrows=get("https://api.kraken.com/0/public/Ticker?pair=GBPUSD")
        if fxrows.get("error"): raise ValueError("FX feed error")
        fxrow=next(iter(fxrows["result"].values()))
        fx=(float(fxrow["a"][0])+float(fxrow["b"][0]))/2
        if not finite(fx) or fx<=0: raise ValueError("invalid FX")
        fx_cache.update(value=fx,at=time.monotonic())
    fx=fx_cache["value"]
    rates={}
    if refresh:
        active={r[0] for r in engine.db.execute("SELECT DISTINCT market FROM accounts WHERE position IS NOT NULL")}
        for m in active:
            try: rates[m]=get_rates(m)
            except Exception as exc: print("Funding history unavailable",m,type(exc).__name__,flush=True)
            time.sleep(1.1)
    payload=get(BASE+"/derivatives/api/v3/tickers")
    now=time.time()
    # Retain quotes for existing positions even if discovery no longer permits entry.
    held={r[0] for r in engine.db.execute("SELECT DISTINCT market FROM accounts WHERE position IS NOT NULL")}
    book=quotes(payload,now,set(specs)|held)
    return engine.step(now,book,bars,fx,specs,rates)


def run(root):
    engine=Research(root);bars={};specs={};hour=-1;fx_cache={};next_refresh=0
    print("PERP 5x | live quote scan ~5s | 12–48h holds | paper only",flush=True)
    while True:
        try:
            current=int(time.time())//HOUR
            refresh=current!=hour and time.monotonic()>=next_refresh
            if refresh: next_refresh=time.monotonic()+60
            report=cycle(engine,bars,specs,refresh,fx_cache)
            if refresh: hour=current
            print("PERP research",report["active"],"active accounts",len(report["positions"]),"open",report["closed"],"closed",round(report["realized"],2),"GBP",flush=True)
        except Exception as exc:
            engine.report(time.time(),{},0,{},str(exc)[:200])
            print("Perp feed error",type(exc).__name__,str(exc)[:200],flush=True)
            time.sleep(30)
            continue
        time.sleep(POLL_SECONDS)
