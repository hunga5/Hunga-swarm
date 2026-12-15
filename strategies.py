"""Independent, falsifiable long-only hypotheses for public spot quotes.

One specification per agent, not one agent per parameter or symbol. Every rule
uses only quotes received at or before the signal. No claim of profitable alpha.
"""
from dataclasses import dataclass
from statistics import median
from typing import Callable

BTC, ETH = "BTC/GBP", "ETH/GBP"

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

REGISTRY=(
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
)
BY_ID={s.id:s for s in REGISTRY}
assert len(BY_ID)==len(REGISTRY)==len({s.signal for s in REGISTRY})
