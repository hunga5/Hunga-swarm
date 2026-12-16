"""Shared public spot survey -> GBP paper execution adapter (no orders).

Only market-local quote hypotheses are portable. No substitution for BTC
execution-flow or six-market-relative hypotheses. One preferred fiat pair
per asset, with same-snapshot GBP conversion; no stablecoin peg assumption.
"""
import math
from collections import deque
from strategies import Quote, BASE_REGISTRY, context_states, STRUCTURAL_REGISTRY

PORTABLE={"quote-drift","sell-exhaustion","range-break","failed-down-break",
          "queue-imbalance","ask-queue-depletion","spread-shock-recovery",
          "bid-led-reprice","bid-liquidity-refill"}
PORTABLE.update(s.id for s in STRUCTURAL_REGISTRY)
LOCAL={"trend","vol","spread","depth","skew"}
FIAT={"GBP","USD","EUR","CAD","AUD","JPY","CHF","NZD","SEK","NOK","MXN","BRL","PLN","HKD","SGD"}
MAX_AGE=75
MAX_GAP=90
COOLDOWN=300
FEE=.004
SLIP=.0003

def parent(s):return s.base_id or s.id
def asset_for(symbol):
    base=str(symbol).upper().split("/")[0]
    return "BTC" if base=="XBT" else base
def portable(s):return parent(s) in PORTABLE and all(c.split(":")[0] in LOCAL for c in s.conditions)

def good(r,t):
    return (r.get("venue_status")=="online" and r.get("scan_state")=="quote observed" and r.get("observed_at")==t
            and all(isinstance(r.get(k),(int,float)) and math.isfinite(r[k]) and r[k]>0 for k in ("bid","ask","bid_size","ask_size"))
            and r["bid"]<=r["ask"])

def symbol(r):
    parts=str(r.get("symbol","")).upper().split("/")
    return tuple(parts) if len(parts)==2 and all(parts) else None

def normalize(report,now,keep=()):
    """Fresh, coherent snapshots only. GBP conversion has executable sides
    and displayed-depth cap; USD/EUR conversions pay an extra modeled leg.
    """
    t=report.get("observed_at",0)
    if not isinstance(t,(int,float)) or not 0<=now-t<=MAX_AGE or report.get("error"):
        return {},{"source_error":"stale or failed survey","eligible_pairs":0,"exclusions":{}}
    valid=[r for r in report.get("pairs",[]) if good(r,t) and symbol(r)]
    fx={"GBP":(1.,1.,math.inf,math.inf,"identity")}
    for currency in ("USD","EUR"):
        direct=next((r for r in valid if symbol(r)==(currency,"GBP")),None)
        inverse=next((r for r in valid if symbol(r)==("GBP",currency)),None)
        if direct:
            r=direct;fx[currency]=(r["bid"],r["ask"],r["bid_size"],r["ask_size"],r["id"])
        elif inverse:
            r=inverse;fx[currency]=(1/r["ask"],1/r["bid"],r["ask_size"]*r["ask"],r["bid_size"]*r["bid"],r["id"])
    preferred={};eligible={};excluded={}
    def exclude(reason):excluded[reason]=excluded.get(reason,0)+1
    for r in report.get("pairs",[]):
        if not good(r,t) or not symbol(r):
            exclude("unavailable or invalid quote");continue
        base,quote=symbol(r)
        if base in FIAT or base==quote:
            exclude("fiat base or self pair");continue
        if quote not in ("GBP","USD","EUR"):
            exclude("unsupported quote currency");continue
        if quote not in fx:
            exclude("missing same-snapshot FX");continue
        # Never claim an alias is an independent economic asset.
        asset=asset_for(base)
        eligible["Kraken:"+r["id"]]=(asset,r)
        rank=("GBP","USD","EUR").index(quote)
        prev=preferred.get(asset)
        if prev is None or (rank,r["id"])<(prev[0],prev[1]["id"]):
            if prev:exclude("alternate pair for same asset")
            preferred[asset]=(rank,r)
        else:exclude("alternate pair for same asset")
    out={}
    selected={"Kraken:"+r["id"]:(asset,r) for asset,(_,r) in preferred.items()}
    held={k:eligible[k] for k in keep if k in eligible and k not in selected}
    alternate_bids={}
    for key,(asset,r) in eligible.items():
        _,cc=symbol(r)
        alternate_bids.setdefault(asset,[]).append((key,r["bid"]*fx[cc][0]))
    for key,(asset,r) in {**selected,**held}.items():
        _,currency=symbol(r);b,a,bs,az,source=fx[currency]
        q=Quote(r["bid"]*b,r["ask"]*a,min(r["bid_size"],bs/r["bid"]),min(r["ask_size"],az/r["ask"]))
        out[key]={"quote":q,"symbol":r["symbol"],"exit_only":key in held,"asset":asset,"quote_currency":currency,
                  "observed_at":t,"fx_source":source,"fx_bid":b,"fx_ask":a,
                  "native_bid":r["bid"],"native_ask":r["ask"],
                  "session_trade_count":r.get("session_trade_count"),"session_volume":r.get("session_volume"),
                  "parity_gap":max((v/q.ask-1 for k,v in alternate_bids[asset] if k!=key),default=None),
                  "fee_rate":FEE*(1 if currency=="GBP" else 2),"slippage":SLIP*(1 if currency=="GBP" else 2)}
    return out,{"source_error":"","eligible_pairs":len(selected),"exclusions":excluded,"fx_currencies":sorted(fx),
                "eligible_symbols":[v["symbol"] for v in out.values() if not v["exit_only"]]}

class Router:
    def __init__(self,structural=False):
        self.last=0;self.hist={};self.rows={};self.context={};self.stats={}
        self.structural=structural;self.extras={}
    def ingest(self,report,now,keep=()):
        rows,stats=normalize(report or {},now,keep);t=(report or {}).get("observed_at",0)
        self.stats=stats
        if stats["source_error"]:
            self.rows={};self.context={};self.hist={};self.extras={}
            return False
        if t<=self.last:return False
        prior=self.last;previous=self.rows
        for m in list(self.hist):
            if m not in rows or t-prior>MAX_GAP:self.hist.pop(m);self.extras.pop(m,None)
        self.rows=rows;self.context={}
        btc=next((row["quote"].mid for row in rows.values() if row["asset"]=="BTC" and not row["exit_only"]),None)
        for m,row in rows.items():
            h=self.hist.setdefault(m,deque(maxlen=40));h.append(row["quote"])
            env={m:list(h)}
            if self.structural:
                ex=self.extras.setdefault(m,{k:deque(maxlen=40) for k in ("parity","beta_pairs","transaction_deltas","volume_deltas")})
                ex["parity"].append(row["parity_gap"])
                if btc and row["asset"]!="BTC":ex["beta_pairs"].append((row["quote"].mid,btc))
                else:ex["beta_pairs"].clear()
                p=previous.get(m,{})
                for key,attr in (("transaction_deltas","session_trade_count"),("volume_deltas","session_volume")):
                    curr,old=row.get(attr),p.get(attr)
                    ex[key].append(curr-old if isinstance(curr,(int,float)) and isinstance(old,(int,float)) and curr>=old and 0<t-prior<=MAX_GAP and t//86400==prior//86400 else None)
                env.update({k:list(v) for k,v in ex.items()})
            env["research_signals"]={s.id:bool(s.signal(env,m)) for s in BASE_REGISTRY if s.id in PORTABLE}
            env["research_context"]={m:context_states(env,m)}
            self.context[m]=env
        self.last=t
        return True
    def market_for(self,s,agent,scope,claimed,cooldowns,eligible=None,priority=None):
        """Use the same observation set for every portable hypothesis; choose
        one compatible opportunity, otherwise evaluate a rotating market."""
        if agent.qty or agent.pending_at:
            return agent.market_key if agent.market_key in self.rows else None
        keys=sorted(k for k,v in self.rows.items() if not v["exit_only"])
        if not keys:return None
        offset=(abs(agent.id)+self.last//30)%len(keys)
        keys=keys[offset:]+keys[:offset]
        if priority:keys.sort(key=priority)
        for m in keys:
            k=(scope,parent(s),self.rows[m]["asset"])
            if k not in claimed and self.last-cooldowns.get(k,-COOLDOWN)>=COOLDOWN and s.signal(self.context[m],m) and (eligible is None or eligible(self.rows[m])):
                return m
        return keys[0]
