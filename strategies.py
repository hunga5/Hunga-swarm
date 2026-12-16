"""Independent, falsifiable long-only hypotheses for public spot quotes.

One specification per agent, not one agent per parameter or symbol. Every rule
uses only quotes received at or before the signal. No claim of profitable alpha.
"""
from dataclasses import dataclass
from statistics import median
from itertools import combinations,product
from typing import Callable

BTC, ETH, SOL, XRP, ADA, DOT = "BTC/GBP", "ETH/GBP", "SOL/GBP", "XRP/GBP", "ADA/GBP", "DOT/GBP"
MARKETS=(BTC,ETH,SOL,XRP,ADA,DOT)

@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    bid_size: float
    ask_size: float

    @property
    def mid(self):
        return (self.bid + self.ask) / 2

    @property
    def spread(self):
        return (self.ask - self.bid) / self.mid

    @property
    def imbalance(self):
        total = self.bid_size + self.ask_size
        return (self.bid_size - self.ask_size) / total if total else 0.

@dataclass(frozen=True)
class Trade:
    id: int
    timestamp: float
    price: float
    size: float
    side: str

@dataclass(frozen=True)
class Strategy:
    id: str
    market: str
    hypothesis: str
    data: str
    entry: str
    exit: str
    signal: Callable
    invalidated: Callable
    hold_seconds: int
    stop: float
    target: float
    max_fraction: float = .1
    kind: str = "base"
    base_id: str = ""
    conditions: tuple = ()


def rising_quotes(h, m):
    q = h[m]
    return len(q) >= 4 and all(a.mid < b.mid for a,b in zip(q[-4:-1],q[-3:])) and q[-1].mid/q[-4].mid-1 > .001

def exhaustion(h,m):
    q=h[m]
    return len(q)>=4 and q[-3].mid/q[-4].mid-1 < -.003 and q[-2].mid < q[-3].mid and q[-1].mid/q[-2].mid-1 > .0005

def range_break(h,m):
    q=h[m]
    return len(q)>=21 and q[-1].mid > max(x.mid for x in q[-21:-1])*1.001

def failed_break(h,m):
    q=h[m]
    if len(q)<22: return False
    floor=min(x.mid for x in q[-22:-2])
    return q[-2].mid < floor*.999 and q[-1].mid > floor*1.0002

def persistent_imbalance(h,m):
    q=h[m]
    return len(q)>=3 and all(x.imbalance>.65 and x.spread<.001 for x in q[-3:])

def ask_depletion(h,m):
    q=h[m]
    if len(q)<2: return False
    p,n=q[-2:]
    return n.ask==p.ask and n.bid==p.bid and p.ask_size>0 and 0<n.ask_size<p.ask_size*.25 and n.bid_size>=p.bid_size*.9 and n.spread<.001

def spread_recovery(h,m):
    q=h[m]
    if len(q)<12: return False
    normal=median(x.spread for x in q[-12:-2])
    p,n=q[-2:]
    return normal>0 and p.spread>max(3*normal,.0015) and p.mid<q[-3].mid*.998 and n.spread<1.5*normal and n.mid>p.mid

def lead_lag(h,m):
    a,b=h[BTC],h[ETH]
    return len(a)>=4 and len(b)>=4 and a[-1].mid/a[-4].mid-1>.002 and abs(b[-1].mid/b[-4].mid-1)<.0005

def relative_dislocation(h,m):
    a,b=h[BTC],h[ETH]
    if min(len(a),len(b))<31: return False
    ratios=[y.mid/x.mid for x,y in zip(a[-31:],b[-31:])]
    center=median(ratios[:-1])
    return ratios[-1]<center*.996 and ratios[-1]>ratios[-2]

def bid_reprice(h,m):
    q=h[m]
    if len(q)<2:return False
    p,n=q[-2:]
    return n.bid>p.bid*1.0003 and n.ask==p.ask and n.spread<p.spread*.6 and n.bid_size>0

def last_down(h,m,e):
    q=h[m]
    return len(q)>=2 and q[-1].mid<q[-2].mid and q[-1].mid<e

def new_low(h,m,e):
    q=h[m]
    return len(q)>=3 and q[-1].mid<min(x.mid for x in q[-3:-1])

def back_in_range(h,m,e):
    q=h[m]
    return len(q)>=21 and q[-1].mid<median(x.mid for x in q[-21:-1])

def imbalance_gone(h,m,e):
    return h[m][-1].imbalance<0

def asks_refilled(h,m,e):
    q=h[m]
    return len(q)>=2 and q[-1].ask_size>2*q[-2].ask_size and q[-1].mid<=e

def spread_widens(h,m,e):
    q=h[m]
    return len(q)>=12 and q[-1].spread>max(.0015,3*median(x.spread for x in q[-12:-1]))

def leader_reverses(h,m,e):
    q=h[BTC]
    return len(q)>=4 and q[-1].mid<q[-4].mid

def ratio_recovers(h,m,e):
    a,b=h[BTC],h[ETH]
    if min(len(a),len(b))<31:return False
    ratios=[y.mid/x.mid for x,y in zip(a[-31:],b[-31:])]
    return ratios[-1]>=median(ratios[:-1])

def bid_retreats(h,m,e):
    q=h[m]
    return len(q)>=2 and q[-1].bid<q[-2].bid

# These strategies consume fresh public BTC/USD executions, not fabricated
# ticks or the GBP quote imbalance used by the original cohort.
def flow_parts(h):
    return h.get("trade_new", []), h.get("trade_previous", [])


def taker_flow(h,m):
    new,_=flow_parts(h)
    if len(new)<4:return False
    buy=sum(x.size for x in new if x.side=="b")
    total=sum(x.size for x in new)
    return total>0 and buy/total>.72 and new[-1].price>new[0].price


def block_follow(h,m):
    new,previous=flow_parts(h)
    if len(previous)<12 or not new:return False
    typical=median(x.size for x in previous[-40:])
    return typical>0 and any(x.side=="b" and x.size>max(.01,8*typical)
                             and new[-1].price>=x.price for x in new)


def sell_absorption(h,m):
    new,previous=flow_parts(h)
    if len(previous)<5 or len(new)<3:return False
    last=previous[-5:]
    total=sum(x.size for x in last)
    sold=sum(x.size for x in last if x.side=="s")
    return total>0 and sold/total>.75 and new[-1].price>max(x.price for x in last) and any(x.side=="b" for x in new)


def sell_flow(h,m,e):
    new,_=flow_parts(h)
    if not new:return False
    total=sum(x.size for x in new)
    return total>0 and sum(x.size for x in new if x.side=="s")/total>.70


def block_rejected(h,m,e):
    new,previous=flow_parts(h)
    return bool(new and previous and new[-1].price<min(x.price for x in previous[-5:]))


def resumed_sell_pressure(h,m,e):
    new,_=flow_parts(h)
    return len(new)>=3 and all(x.side=="s" for x in new[-3:]) and new[-1].price<new[-3].price

def returns(h,n):
    if any(len(h.get(m,[]))<n+1 for m in MARKETS):return {}
    return {m:h[m][-1].mid/h[m][-n-1].mid-1 for m in MARKETS}

def breadth_lag(h,m):
    r=returns(h,3)
    return bool(r and sum(v>.0005 for k,v in r.items() if k!=m)>=4 and -.001<r[m]<.0002)

def rank_rotation(h,m):
    new=returns(h,3)
    if not new or any(len(h[x])<7 for x in MARKETS):return False
    old={x:h[x][-4].mid/h[x][-7].mid-1 for x in MARKETS}
    return old[m]<median(old.values()) and new[m]==max(new.values()) and new[m]>.0004 and abs(new[BTC])<.001

def dispersion_converges(h,m):
    r=returns(h,3)
    if not r or any(len(h[x])<7 for x in MARKETS):return False
    prior={x:h[x][-4].mid/h[x][-7].mid-1 for x in MARKETS}
    return prior[m]<median(prior.values())-.001 and r[m]>median(r.values()) and max(r.values())-min(r.values()) < max(prior.values())-min(prior.values())

def defensive_strength(h,m):
    r=returns(h,4)
    return bool(r and sum(v<-.0004 for k,v in r.items() if k!=m)>=4 and r[m]>.0003)

def vwap_reclaim(h,m):
    new,prior=flow_parts(h)
    if len(prior)<10 or len(new)<2:return False
    prior=prior[-20:]
    vwap=sum(x.price*x.size for x in prior)/sum(x.size for x in prior)
    return prior[-1].price<vwap and new[0].price<=vwap<new[-1].price

def small_buy_barrage(h,m):
    new,_=flow_parts(h)
    if len(new)<5:return False
    buys=[x for x in new if x.side=="b"]
    return len(buys)/len(new)>=.8 and sum(x.size for x in buys)<.5*sum(x.size for x in new) and new[-1].price>new[0].price

def price_acceptance(h,m):
    new,p=flow_parts(h)
    if len(p)<5 or not new:return False
    tail=p[-5:];level=tail[-1].price
    return all(x.price==level for x in tail) and {x.side for x in tail}=={"b","s"} and new[-1].price>level

def bid_refill(h,m):
    q=h[m]
    if len(q)<3:return False
    a,b,c=q[-3:]
    return a.bid==b.bid==c.bid and b.bid_size<a.bid_size*.5 and c.bid_size>max(2*b.bid_size,a.bid_size) and c.ask_size<=b.ask_size

def breadth_fades(h,m,e):
    r=returns(h,3)
    return bool(r and sum(v<0 for v in r.values())>=4)
def rank_fades(h,m,e):
    r=returns(h,3)
    return bool(r and r[m]<median(r.values()))
def spread_shock_again(h,m,e):
    r=returns(h,3)
    return bool(r and r[m]<min(r[x] for x in MARKETS if x!=m))
def vwap_lost(h,m,e):
    new,p=flow_parts(h)
    if not new or len(p)<10:return False
    p=p[-20:]
    return new[-1].price<sum(x.price*x.size for x in p)/sum(x.size for x in p)

BASE_REGISTRY=(
    Strategy("quote-drift",BTC,"Repeated upward repricing may persist.","4 midquotes","3 successive increases and >10 bp cumulative drift","Down tick below entry or risk/time cap",rising_quotes,last_down,60,.006,.015),
    Strategy("sell-exhaustion",ETH,"A sharp sell impulse followed by a new low and bounce may exhaust sellers.","4 midquotes","Drop >30 bp, lower quote, then rebound >5 bp","Fresh low or risk/time cap",exhaustion,new_low,120,.008,.018),
    Strategy("range-break",BTC,"A breach of the observed range may attract continuation.","21 midquotes","Mid > prior 20-quote high +10 bp","Back below rolling range median or risk/time cap",range_break,back_in_range,180,.008,.02),
    Strategy("failed-down-break",ETH,"A downside range breach that immediately fails may trap sellers.","22 midquotes","Break prior low by >10 bp then reclaim by >2 bp","New low or risk/time cap",failed_break,new_low,150,.008,.018),
    Strategy("queue-imbalance",BTC,"Persistent bid-heavy top-of-book queues may precede upward repricing.","3 bid/ask quotes and sizes","3 snapshots with imbalance >0.65, spread <10 bp","Ask-heavy queue or risk/time cap",persistent_imbalance,imbalance_gone,45,.005,.012),
    Strategy("ask-queue-depletion",ETH,"Rapid depletion at an unchanged ask may precede an upward quote move.","2 bid/ask quotes and sizes","Ask queue falls >75% without repricing; bid queue retained","Ask refills without appreciation or risk/time cap",ask_depletion,asks_refilled,60,.005,.012),
    Strategy("spread-shock-recovery",BTC,"Liquidity normalization after a downward spread shock may restore prices.","12 bid/ask quotes","Spread triples during downward shock, then narrows with rebound","Renewed spread shock or risk/time cap",spread_recovery,spread_widens,180,.009,.02),
    Strategy("btc-leads-eth",ETH,"An abrupt BTC move may reach ETH with a delay.","4 synchronized BTC and ETH midquotes","BTC rises >20 bp while ETH moves <5 bp","BTC reverses or risk/time cap",lead_lag,leader_reverses,120,.007,.015),
    Strategy("eth-relative-reversion",ETH,"A rebound from ETH underperformance versus BTC may close a relative-price dislocation.","31 synchronized BTC and ETH midquotes","ETH/BTC ratio >40 bp below rolling median, ticking up","Ratio reaches median or risk/time cap",relative_dislocation,ratio_recovers,240,.01,.02),
    Strategy("bid-led-reprice",BTC,"A rising bid toward a stationary ask may precede two-sided repricing.","2 bid/ask quotes and sizes","Bid rises >3 bp, ask unchanged, spread narrows >40%","Bid retreats or risk/time cap",bid_reprice,bid_retreats,60,.005,.012),
    Strategy("usd-buy-flow",BTC,"Persistent signed buying in the liquid BTC/USD market may lead BTC/GBP repricing.","Fresh BTC/USD public executions and BTC/GBP quotes","At least 4 new prints, buy volume share >72%, rising execution price","Sell volume share >70% or risk/time cap",taker_flow,sell_flow,90,.007,.015),
    Strategy("usd-block-follow",BTC,"Unusually large BTC/USD buy executions may reveal demand not represented by typical prints.","Fresh BTC/USD executions plus 12 prior prints","Buy print exceeds 8x prior median and 0.01 BTC with no subsequent rejection in batch","Executed price falls below last 5 prior prints or risk/time cap",block_follow,block_rejected,150,.008,.018),
    Strategy("usd-sell-absorption",BTC,"A sell-dominated execution sequence that is reclaimed by new buys may indicate absorption.","Fresh BTC/USD executions and 5 prior prints","Prior sell volume >75%, new prints reclaim prior high with a buy","Three consecutive falling sell executions or risk/time cap",sell_absorption,resumed_sell_pressure,120,.008,.018),
    Strategy("broad-market-thrust",SOL,"A broad advance may precede a lagging SOL repricing.","Six synchronized GBP market quotes","Four other markets rise while SOL is flat or slightly down","Broad market reverses or risk/time cap",breadth_lag,breadth_fades,120,.008,.018),
    Strategy("cross-sectional-rotation",XRP,"A laggard becoming the relative leader can indicate rotation rather than a market-wide rally.","Six market returns in consecutive windows","Prior below-median XRP return, then best return while BTC stable","Relative rank drops below median or risk/time cap",rank_rotation,rank_fades,150,.009,.02),
    Strategy("dispersion-convergence",ADA,"Contraction in cross-market dispersion may be accompanied by recovery in previously weak ADA.","Six market returns in consecutive windows","ADA was unusually weak, now above median as return dispersion narrows","ADA becomes weakest again or risk/time cap",dispersion_converges,spread_shock_again,180,.01,.02),
    Strategy("defensive-relative-strength",DOT,"Resilience during a broad decline may indicate demand specific to DOT.","Six synchronized market returns","Four other markets decline and DOT rises","Relative strength lost or risk/time cap",defensive_strength,rank_fades,180,.009,.018),
    Strategy("execution-vwap-reclaim",BTC,"Reclaim of recent USD traded-volume weighted price may signal a shift in accepted value.","Fresh BTC/USD prints and recent traded VWAP","Prior and first new prints below VWAP, final new print above","Price below recent traded VWAP or risk/time cap",vwap_reclaim,vwap_lost,120,.008,.018),
    Strategy("small-buy-barrage",BTC,"Many small buys can move the clearing price despite larger sell notional.","Fresh BTC/USD transaction count and volume","At least five prints, >=80% buys by count but <50% by size, price rising","Sell volume domination or risk/time cap",small_buy_barrage,sell_flow,90,.007,.015),
    Strategy("two-sided-price-acceptance",BTC,"Repeated executions by both sides at one price followed by an upward break may signal repricing.","Prior five BTC/USD prints and fresh executions","Five prior prints at same price on both sides, then price breaks up","Price rejected below earlier execution range or risk/time cap",price_acceptance,block_rejected,100,.007,.015),
    Strategy("bid-liquidity-refill",ETH,"A depleted bid which rapidly refills without repricing may indicate replenished demand.","Three ETH/GBP best bid/ask size snapshots","Bid size falls below half then refills above original at unchanged bid; asks do not grow","Bid retreats or risk/time cap",bid_refill,bid_retreats,90,.007,.015),
)

# Regimes are distinct observable economic conditions, not alternate parameter
# values. Generated challengers deliberately test conditional versions of base
# mechanisms. They are NOT claimed to be 1,000 independent economic mechanisms.
GATE_LABELS={
 "trend:up":"local directional drift up","trend:down":"local directional drift down",
 "vol:expanding":"realized movement expanding","vol:contracting":"realized movement contracting",
 "spread:narrow":"spread unusually narrow","spread:wide":"spread unusually wide (under execution cap)",
 "depth:build":"displayed liquidity building","depth:withdraw":"displayed liquidity withdrawing",
 "skew:bid":"bid-dominant queue","skew:ask":"ask-dominant queue",
 "breadth:up":"majority of six markets advancing","breadth:down":"majority of six markets declining",
 "flow:buy":"fresh USD executed buy volume dominant","flow:sell":"fresh USD executed sell volume dominant",
 "activity:burst":"fresh print rate elevated","activity:quiet":"fresh print rate subdued",
 "relative:strong":"market return above cross-market median","relative:weak":"market return below cross-market median",
}
GATE_DIMENSIONS=tuple(dict.fromkeys(x.split(":")[0] for x in GATE_LABELS))
# Exclude obvious self-confirmations and contradictions; deeper empirical
# correlation review is a separate research task, not inferred from IDs.
EXCLUDES={
 "quote-drift":{"trend"},"sell-exhaustion":{"trend"},"range-break":{"trend"},"failed-down-break":{"trend"},
 "queue-imbalance":{"skew"},"ask-queue-depletion":{"depth","skew"},"spread-shock-recovery":{"spread","trend"},
 "btc-leads-eth":{"relative","breadth"},"eth-relative-reversion":{"relative"},"bid-led-reprice":{"spread","trend"},
 "usd-buy-flow":{"flow"},"usd-block-follow":{"flow"},"usd-sell-absorption":{"flow"},
 "broad-market-thrust":{"breadth","relative"},"cross-sectional-rotation":{"relative"},"dispersion-convergence":{"relative"},
 "defensive-relative-strength":{"breadth","relative"},"execution-vwap-reclaim":{"flow"},
 "small-buy-barrage":{"flow"},"two-sided-price-acceptance":{"activity"},"bid-liquidity-refill":{"depth","skew"},
}

def context_states(h,m):
    states=set();q=h.get(m,[])
    if len(q)>=5:
        drift=q[-1].mid/q[-5].mid-1
        if drift>0:states.add("trend:up")
        if drift<0:states.add("trend:down")
        depth=q[-1].bid_size+q[-1].ask_size;old=q[-5].bid_size+q[-5].ask_size
        if old and depth>old*1.2:states.add("depth:build")
        if old and depth<old*.8:states.add("depth:withdraw")
    if q:
        if q[-1].imbalance>.2:states.add("skew:bid")
        if q[-1].imbalance<-.2:states.add("skew:ask")
    if len(q)>=13:
        normal=median(x.spread for x in q[-13:-1])
        if normal and q[-1].spread<normal*.8:states.add("spread:narrow")
        if normal and normal*1.2<q[-1].spread<.003:states.add("spread:wide")
        rr=[abs(b.mid/a.mid-1) for a,b in zip(q[-13:-1],q[-12:])]
        past=median(rr[:-4]);recent=median(rr[-4:])
        if recent>past*1.5 and recent>0:states.add("vol:expanding")
        if past>0 and recent<past*.65:states.add("vol:contracting")
    r=returns(h,3)
    if r:
        if sum(v>0 for v in r.values())>=4:states.add("breadth:up")
        if sum(v<0 for v in r.values())>=4:states.add("breadth:down")
        center=median(r.values())
        if r[m]>center:states.add("relative:strong")
        if r[m]<center:states.add("relative:weak")
    new,prior=flow_parts(h)
    if new:
        total=sum(x.size for x in new);buy=sum(x.size for x in new if x.side=="b")
        if total and buy/total>.6:states.add("flow:buy")
        if total and buy/total<.4:states.add("flow:sell")
        if len(new)>=12:states.add("activity:burst")
        if 1<=len(new)<=3:states.add("activity:quiet")
    return frozenset(states)

def prepare_research(h):
    h["research_signals"]={s.id:bool(s.signal(h,s.market)) for s in BASE_REGISTRY}
    h["research_context"]={m:context_states(h,m) for m in MARKETS}

def make_challenger(base,conditions):
    conditions=tuple(conditions)
    def signal(h,m):
        cache=h.get("research_signals")
        event=cache[base.id] if cache is not None else base.signal(h,m)
        if not event:return False
        regimes=h.get("research_context")
        return all(c in (regimes[m] if regimes is not None else context_states(h,m)) for c in conditions)
    def exit_rule(h,m,e):
        # Invalidate only on the base event's exit or when the opposite state of
        # an originally required context becomes observable (not missing data).
        regimes=h.get("research_context")
        states=regimes[m] if regimes is not None else context_states(h,m)
        dimensions={c.split(":")[0] for c in conditions}
        contradicts=any(x.split(":")[0] in dimensions and x not in conditions for x in states)
        return contradicts or base.invalidated(h,m,e)
    semantics=" and ".join(GATE_LABELS[c] for c in conditions)
    name=base.id+"__"+"__".join(c.replace(":","-") for c in conditions)
    return Strategy(name,base.market,base.hypothesis+" Conditional hypothesis: "+semantics+" may change net expectancy.",
        base.data+"; "+semantics,base.entry+" AND "+semantics,
        base.exit+" OR a required context reverses",signal,exit_rule,base.hold_seconds,base.stop,base.target,
        base.max_fraction,"conditional",base.id,conditions)

def generate_challengers(limit):
    # Round-robin by parent event, first single contexts then pairs then triples.
    # Do not create variants by changing numeric thresholds, markets or holds.
    out=[]
    for n in (1,2,3):
        pools=[]
        for base in BASE_REGISTRY:
            dims=[d for d in GATE_DIMENSIONS if d not in EXCLUDES[base.id]]
            combos=[]
            for ds in combinations(dims,n):
                combos.extend(product(*(tuple(k for k in GATE_LABELS if k.split(":")[0]==d) for d in ds)))
            pools.append(iter(combos))
        while len(out)<limit:
            before=len(out)
            for base,pool in zip(BASE_REGISTRY,pools):
                try:conditions=next(pool)
                except StopIteration:continue
                out.append(make_challenger(base,conditions))
                if len(out)>=limit:return tuple(out)
            if len(out)==before:break
    return tuple(out)

_CANDIDATES=generate_challengers(1000-len(BASE_REGISTRY)+256)
REGISTRY=BASE_REGISTRY+_CANDIDATES[:1000-len(BASE_REGISTRY)]
# A separate watchlist evaluates candidate event/context observations without
# assigning capital or claiming that frequency predicts profitability.
SHADOW_REGISTRY=_CANDIDATES[1000-len(BASE_REGISTRY):]
assert len(SHADOW_REGISTRY)==256
BY_ID={s.id:s for s in REGISTRY}
assert len(REGISTRY)==len(BY_ID)==1000
assert len({(s.base_id or s.id,s.conditions) for s in REGISTRY})==1000


# Finite, predeclared context hypothesis search space. Newly promoted probes
# are replenished without reusing a previously tested probe.
EVOLUTION_POOL=generate_challengers(1000-len(BASE_REGISTRY)+1536)[1000-len(BASE_REGISTRY):]
assert len(EVOLUTION_POOL)>=len(SHADOW_REGISTRY)
assert [x.id for x in EVOLUTION_POOL[:len(SHADOW_REGISTRY)]]==[x.id for x in SHADOW_REGISTRY]
ALL_BY_ID={**BY_ID,**{s.id:s for s in EVOLUTION_POOL}}
PROBE_ID={s.id:-i-1 for i,s in enumerate(EVOLUTION_POOL)}

# Structurally different research candidates, not additional conditional variants.
# These run only in the wide observation path and have a longer explicit horizon.
def parity_entry(h,m):
    gaps=h.get("parity",[])
    return len(gaps)>=3 and all(x is not None and x>.012 for x in gaps[-3:]) and gaps[-1]<gaps[-2]
def parity_exit(h,m,e):
    g=h.get("parity",[])
    return bool(g and (g[-1] is None or g[-1]<=.001))

def beta_residual(h,m):
    # Estimate local beta on prior 24 synchronized returns, then evaluate
    # a separate two-observation cumulative residual. BTC never predicts itself.
    pairs=h.get("beta_pairs",[])
    if len(pairs)<27:return None
    from statistics import mean,stdev
    ys=[b[0]/a[0]-1 for a,b in zip(pairs[-27:-1],pairs[-26:])]
    xs=[b[1]/a[1]-1 for a,b in zip(pairs[-27:-1],pairs[-26:])]
    x0,y0=mean(xs[:-2]),mean(ys[:-2])
    den=sum((x-x0)**2 for x in xs[:-2])
    if den<1e-8:return None
    beta=sum((x-x0)*(y-y0) for x,y in zip(xs[:-2],ys[:-2]))/den
    errors=[y-y0-beta*(x-x0) for x,y in zip(xs[:-2],ys[:-2])]
    scale=stdev(errors)
    r=[y-y0-beta*(x-x0) for x,y in zip(xs[-2:],ys[-2:])]
    return r,scale
def residual_entry(h,m):
    v=beta_residual(h,m)
    return bool(v and v[0][0]<-max(.012,3*v[1]) and 0<v[0][1]<-v[0][0]*.6)
def residual_exit(h,m,e):
    v=beta_residual(h,m)
    return bool(v and (sum(v[0])>=0 or v[0][-1]<-.008))

def dormant_quote_entry(h,m):
    # Three consecutive ticker intervals without executed trades. A downward
    # quote repricing is not confirmed by executions; activity then resumes.
    q=h[m];n=h.get("transaction_deltas",[])
    return (len(q)>=5 and len(n)>=4 and n[-4:-1]==[0,0,0] and n[-1] is not None and n[-1]>0
            and q[-2].mid/q[-5].mid-1<-.018 and q[-1].mid/q[-2].mid-1>.002)
def dormant_quote_exit(h,m,e):
    return bool(h[m] and h[m][-1].mid/e-1<-.012)

def asymmetric_impact(h,m):
    q=h[m];v=h.get("volume_deltas",[])
    if len(q)<13 or len(v)<12 or any(x is None or x<=0 for x in v[-12:]):return False
    rr=[b.mid/a.mid-1 for a,b in zip(q[-13:-1],q[-12:])]
    impact=[r/volume for r,volume in zip(rr,v[-12:])]
    up=[x for x in impact if x>0];down=[-x for x in impact if x<0]
    return (len(up)>=3 and len(down)>=3 and median(up)>3*median(down)
            and sum(rr)>.012 and rr[-1]>0)
def asymmetric_exit(h,m,e):
    q=h[m]
    return len(q)>=4 and q[-1].mid/q[-4].mid-1<-.008

STRUCTURAL_REGISTRY=(
    Strategy("cross-fiat-parity-dislocation",BTC,
        "A persistent executable converted discount to an alternate quote currency may close as traders arbitrage parity.",
        "Same-snapshot GBP-converted bid/ask and alternate fiat pair; three observations",
        "Alternate normalized bid exceeds preferred ask by >1.2% three times, discount begins narrowing",
        "Discount closes/disappears, hard risk or 30-minute time cap",parity_entry,parity_exit,1800,.02,.03),
    Strategy("dynamic-beta-residual-recovery",BTC,
        "An asset-specific negative innovation after removing fitted BTC exposure may partially reverse.",
        "27 aligned asset/BTC wide midquote observations; fit on preceding 24 returns",
        "Negative residual exceeds 1.2% and 3 historical residual SD, then partially recovers",
        "Recent residual recovers or deteriorates, hard risk or 45-minute cap",residual_entry,residual_exit,2700,.025,.035),
    Strategy("unexecuted-quote-displacement",BTC,
        "Downward quotes unsupported by executions during a trade drought may overstate clearing-price pressure.",
        "Same-pair cumulative UTC-day execution count and five quotes; four contiguous deltas",
        "Three zero-print intervals with >1.8% downward repricing, then trades resume and quote rises",
        "Further adverse move, hard risk or 30-minute cap",dormant_quote_entry,dormant_quote_exit,1800,.02,.03),
    Strategy("asymmetric-realized-price-impact",BTC,
        "Upward price impact per executed unit relative to downward impact may indicate asymmetric liquidity resilience.",
        "13 normalized quotes and 12 positive contiguous native executed-volume deltas",
        "At least three up/down moves; median positive impact >3x negative, cumulative move >1.2%",
        "Renewed 3-observation downward pressure, hard risk or 60-minute cap",asymmetric_impact,asymmetric_exit,3600,.025,.04),
)
ALL_BY_ID.update({s.id:s for s in STRUCTURAL_REGISTRY})
PROBE_ID.update({s.id:-len(EVOLUTION_POOL)-i-1 for i,s in enumerate(STRUCTURAL_REGISTRY)})
