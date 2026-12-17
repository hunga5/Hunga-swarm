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


def quotes(payload, now):
    if payload.get("result") != "success" or abs(now-timestamp(payload["serverTime"])) > MAX_AGE:
        raise ValueError("stale perpetual ticker response")
    result = {}
    for row in payload["tickers"]:
        m = row["symbol"]
        if m not in MARKETS or row.get("tag") != "perpetual" or row.get("suspended"):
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


def signals(h, btc=None):
    """Return signed signals, computed solely on already completed candles."""
    if len(h)!=LOOKBACK or not contiguous(h):
        return {}
    b=h[-1]; prior=h[:-1]; r=b.c/h[-25].c-1; recent=b.c/h[-7].c-1
    hi=max(x.h for x in prior[-24:]); lo=min(x.l for x in prior[-24:])
    vols=[x.v for x in prior[-24:]]
    v=b.v/mean(vols) if mean(vols)>0 else 0
    ranges=[(x.h-x.l)/x.c for x in prior]
    result={}
    if r>.025 and recent>.008 and v>=1: result["persistent-trend"]=1
    if r<-.025 and recent<-.008 and v>=1: result["persistent-trend"]=-1
    if mean(ranges[-6:])<.75*mean(ranges[-30:-6]) and v>=1.3:
        if b.c>hi: result["compressed-range-break"]=1
        elif b.c<lo: result["compressed-range-break"]=-1
    if b.l<lo and b.c>lo and r<0 and b.c>b.o: result["failed-range-break"]=1
    elif b.h>hi and b.c<hi and r>0 and b.c<b.o: result["failed-range-break"]=-1
    if btc and len(btc)==LOOKBACK and btc[-1].t==b.t and contiguous(btc):
        excess=r-(btc[-1].c/btc[-25].c-1)
        if excess>.025 and r>.01 and recent>0: result["relative-rotation"]=1
        elif excess<-.025 and r<-.01 and recent<0: result["relative-rotation"]=-1
    if v>=2 and r<-.035 and b.l<b.o*.98 and b.c>b.l*1.015: result["volume-exhaustion"]=1
    elif v>=2 and r>.035 and b.h>b.o*1.02 and b.c<b.h*.985: result["volume-exhaustion"]=-1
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
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY,market TEXT,hypothesis TEXT,balance REAL,last_bar INTEGER DEFAULT 0,position TEXT,entries INTEGER DEFAULT 0,leverage INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS fills(id INTEGER PRIMARY KEY,account TEXT,data TEXT);
        CREATE TABLE IF NOT EXISTS funding(market TEXT,hour INTEGER,rate REAL,PRIMARY KEY(market,hour));
        """)
        with self.db:
            for m in MARKETS:
                for name in HYPOTHESES:
                    if m==MARKETS[0] and name=="relative-rotation": continue
                    for leverage in LEVERAGES:
                        self.db.execute("INSERT OR IGNORE INTO accounts(id,market,hypothesis,balance,leverage) VALUES(?,?,?,?,?)",(f"{m}:{name}:{leverage}x",m,name,START,leverage))

    def step(self, now, book, bars, fx, specs, rates):
        if not finite(fx) or fx<=0: raise ValueError("missing FX")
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
                    self.db.execute("UPDATE accounts SET balance=balance+?,position=NULL,last_bar=? WHERE id=?",(value["net"],int(now)//HOUR*HOUR-HOUR,a["id"]))
                    continue
                if a["leverage"] not in LEVERAGES: continue
                h=bars.get(m)
                if not h or m not in specs or h[-1].t+HOUR!=int(now)//HOUR*HOUR or h[-1].t<=a["last_bar"]: continue
                # Process each completed signal bar once; no retrospective fills.
                self.db.execute("UPDATE accounts SET last_bar=? WHERE id=?",(h[-1].t,a["id"]))
                # Fresh entry opportunity only in first 10 minutes following bar close.
                if now-h[-1].t-HOUR>600: continue
                side=signals(h,bars.get(MARKETS[0]) if m!=MARKETS[0] else None).get(a["hypothesis"])
                if not side: continue
                spread=(q.ask-q.bid)/((q.ask+q.bid)/2)
                if spread+2*(FEE+SLIP)>MAX_ENTRY_COST: continue
                # Volatility capacity screen, not an expected-return forecast.
                if mean((b.h-b.l)/b.c for b in h[-24:])*math.sqrt(HYPOTHESES[a["hypothesis"]]) < .018: continue
                price=execution(q,side)
                precision=specs[m]
                qty=math.floor(max(0,a["balance"])*POSITION_FRACTION*a["leverage"]*fx/price*10**precision)/10**precision
                if qty<=0 or qty>(q.ask_size if side==1 else q.bid_size): continue
                p=dict(account=a["id"],market=m,hypothesis=a["hypothesis"],side=side,
                       direction="LONG" if side==1 else "SHORT",entry=price,quantity=qty,
                       notional_gbp=qty*price/fx,leverage=a["leverage"],margin_gbp=qty*price/fx/a["leverage"],
                       entry_fee=qty*price*FEE/fx,
                       opened=now,signal_bar=h[-1].t,hold_hours=HYPOTHESES[a["hypothesis"]])
                self.db.execute("UPDATE accounts SET position=?,entries=entries+1 WHERE id=?",(json.dumps(p),a["id"]))
        return self.report(now,book,fx,bars)

    def report(self,now,book,fx,bars,error=""):
        accounts=[dict(a) for a in self.db.execute("SELECT * FROM accounts ORDER BY id")]
        active_accounts=[a for a in accounts if a["leverage"] in LEVERAGES]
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
                    hypotheses=HYPOTHESES,accounts=len(active_accounts),distinct_hypotheses=len(HYPOTHESES),
                    retired_accounts=len(accounts)-len(active_accounts),
                    active=sum(a["entries"]>0 for a in active_accounts),positions=positions,
                    closed=len(fills),wins=sum(f["net"]>0 for f in fills),
                    realized=sum(f["net"] for f in fills),fees=sum(f["fees"] for f in fills),
                    funding=sum(f["funding"] for f in fills),recent_fills=fills[:200],main_balance=START,
                    account_status=[{k:a[k] for k in ("id","market","hypothesis","balance","entries","last_bar","leverage")} for a in accounts if a["leverage"] in LEVERAGES or a["position"]],
                    leverage_cohorts=[dict(leverage=l,accounts=sum(a["leverage"]==l for a in accounts),
                    closed=sum(f["leverage"]==l for f in fills),realized=sum(f["net"] for f in fills if f["leverage"]==l)) for l in LEVERAGES])
        path=self.root/f"perp-{self.mode}-report.json"; tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,allow_nan=False));tmp.replace(path)
        return result


def get_specs():
    payload=get(BASE+"/derivatives/api/v3/instruments")
    return {i["symbol"]:int(i["contractValueTradePrecision"]) for i in payload["instruments"]
            if i["symbol"] in MARKETS and i.get("tradeable") and not i.get("suspended")
            and i.get("type")=="flexible_futures" and i.get("contractSize")==1 and i.get("quote")=="USD"}


def get_rates(market):
    p=get(BASE+"/derivatives/api/v3/historical-funding-rates?symbol="+market)
    if p.get("result")!="success": raise ValueError("funding unavailable")
    return {int(timestamp(x["timestamp"])):float(x["fundingRate"]) for x in p["rates"]}


def cycle(engine, bars, specs, refresh):
    if refresh:
        specs.clear(); specs.update(get_specs()); bars.clear()
        for m in MARKETS:
            try:
                p=get(BASE+"/api/charts/v1/trade/"+m+"/1h?from="+str(int(time.time())-80*HOUR))
                bars[m]=candles(p,time.time())
            except Exception as exc: print("Perp candle unavailable",m,type(exc).__name__,flush=True)
            time.sleep(1.1)
    fxrows=get("https://api.kraken.com/0/public/Ticker?pair=GBPUSD")
    if fxrows.get("error"): raise ValueError("FX feed error")
    fxrow=next(iter(fxrows["result"].values()))
    fx=(float(fxrow["a"][0])+float(fxrow["b"][0]))/2
    rates={}
    if refresh:
        active={r[0] for r in engine.db.execute("SELECT DISTINCT market FROM accounts WHERE position IS NOT NULL")}
        for m in active:
            try: rates[m]=get_rates(m)
            except Exception as exc: print("Funding history unavailable",m,type(exc).__name__,flush=True)
            time.sleep(1.1)
    payload=get(BASE+"/derivatives/api/v3/tickers")
    now=time.time(); book=quotes(payload,now)
    return engine.step(now,book,bars,fx,specs,rates)


def run(root):
    engine=Research(root);bars={};specs={};hour=-1
    while True:
        try:
            current=int(time.time())//HOUR
            report=cycle(engine,bars,specs,current!=hour)
            hour=current if len(bars)==len(MARKETS) else -1
            print("PERP research",report["active"],"active accounts",len(report["positions"]),"open",report["closed"],"closed",round(report["realized"],2),"GBP",flush=True)
        except Exception as exc:
            engine.report(time.time(),{},0,{},str(exc)[:200])
            print("Perp feed error",type(exc).__name__,flush=True)
        time.sleep(30)
