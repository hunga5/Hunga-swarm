"""HUNGA SWARM independent hypothesis cohort, forward paper only."""
import json, math, sqlite3, time, urllib.request, uuid
from pathlib import Path
from datetime import datetime, timezone
from collections import deque
from dataclasses import dataclass, asdict
from strategies import BTC, ETH, Quote, Trade, REGISTRY, BY_ID

FEE=.004
SLIP=.0003
START=500.
CAPACITY=1000
MAX_GAP=20
MARKETS=(BTC,ETH)
RELEASE="hypotheses-v2-flow"
LIMITATIONS=[
    "Public Kraken REST spot quotes, sampled at local receipt time. New BTC/USD execution feed uses exchange trade IDs/timestamps and is polled at low frequency.",
    "Spot long-only simulated next-quote entries and exits; no perpetual, leveraged or real orders.",
    "Assumed 0.4% taker fee and 0.03% additional slippage per side, plus quoted spread; not guaranteed live costs.",
    "Top-of-book displayed size is a cap, not a guarantee of fill. Agents do not compete for simulated liquidity.",
    "Free Render hosting can sleep; SQLite and reports are ephemeral and may reset on restart/redeploy.",
    "New independent cohort; legacy four-family fills are not included. Monthly holdout and main-portfolio allocation are not implemented.",
]

def parse_quotes(raw):
    if raw.get("error"): raise ValueError("Kraken error")
    out={}
    for k,v in raw["result"].items():
        m={"XXBTZGBP":BTC,"XBTGBP":BTC,"BTCGBP":BTC,"XETHZGBP":ETH,"ETHGBP":ETH}.get(k)
        if not m: continue
        q=Quote(float(v["b"][0]),float(v["a"][0]),float(v["b"][2]),float(v["a"][2]))
        if not all(math.isfinite(x) for x in (q.bid,q.ask,q.bid_size,q.ask_size)) or not (0<q.bid<=q.ask and q.bid_size>=0 and q.ask_size>=0):
            raise ValueError("Invalid quote")
        out[m]=q
    if set(out)!=set(MARKETS): raise ValueError("Incomplete quotes")
    return out

def parse_trades(raw):
    if raw.get("error"):raise ValueError("Kraken trade error")
    result=raw["result"]
    rows=result.get("XXBTZUSD",result.get("XBTUSD",result.get("BTCUSD")))
    if not isinstance(rows,list):raise ValueError("Missing BTC/USD executions")
    cursor=str(result["last"])
    if not cursor.isdigit():raise ValueError("Invalid trade cursor")
    out=[]
    for row in rows:
        x=Trade(int(row[6]),float(row[2]),float(row[0]),float(row[1]),row[3])
        if x.id<0 or not all(math.isfinite(v) and v>0 for v in (x.timestamp,x.price,x.size)) or x.side not in ("b","s"):
            raise ValueError("Invalid execution")
        out.append(x)
    return cursor,sorted(out,key=lambda x:x.id)

class TradeFeed:
    """First batch seeds only a cursor. Never treat retrospective prints as forward."""
    def __init__(self):
        self.cursor=None;self.last_id=-1;self.last_poll=0
        self.start=time.time();self.error="";self.samples=0
    def poll(self):
        if time.monotonic()-self.last_poll<6:return []
        self.last_poll=time.monotonic()
        try:
            query="pair=XBTUSD&count=1000"+("&since="+self.cursor if self.cursor else "")
            with urllib.request.urlopen("https://api.kraken.com/0/public/Trades?"+query,timeout=5) as f:
                cursor,rows=parse_trades(json.load(f))
            now=time.time()
            first=self.cursor is None
            self.cursor=cursor;fresh=[]
            for x in rows:
                if x.id<=self.last_id:continue
                self.last_id=x.id
                if not first and max(self.start,now-20)<=x.timestamp<=now+2:fresh.append(x)
            self.samples+=len(fresh);self.error=""
            return fresh
        except Exception as exc:
            self.error=type(exc).__name__;return []

def public_quotes():
    with urllib.request.urlopen("https://api.kraken.com/0/public/Ticker?pair=XBTGBP,ETHGBP",timeout=10) as f:
        return parse_quotes(json.load(f))

@dataclass
class Agent:
    id:int
    family:str
    cash:float=START
    qty:float=0.
    entry:float=0.
    entry_fee:float=0.
    entry_mid:float=0.
    opened:int=0
    signal_at:int=0
    pending_at:int=0
    exit_pending_at:int=0
    exit_pending_reason:str=""
    trades:int=0
    entries:int=0
    fees:float=0.
    peak:float=START
    drawdown:float=0.
    realized:float=0.
    evaluated:int=0
    signals:int=0
    rejected_entries:int=0
    spread_blocks:int=0

    def equity(self,q):
        # Conservative liquidation mark (estimated exit fee/slippage included).
        return self.cash+self.qty*q.bid*(1-SLIP)*(1-FEE)

    def step(self,t,h,q):
        s=BY_ID[self.family]
        fill=None
        self.evaluated+=1
        if self.qty:
            if self.exit_pending_at and t>self.exit_pending_at and q.bid_size>=self.qty:
                p=q.bid*(1-SLIP);fee=self.qty*p*FEE
                net=self.qty*(p-self.entry)-fee-self.entry_fee
                self.cash+=self.qty*p-fee;self.fees+=fee;self.trades+=1;self.realized+=net
                fill=(self.id,self.family,s.market,self.signal_at,self.opened,t,self.entry,p,self.qty,net,self.entry_fee+fee,self.exit_pending_reason)
                self.qty=0.;self.pending_at=0;self.exit_pending_at=0;self.exit_pending_reason=""
            elif not self.exit_pending_at:
                estimated=q.bid*(1-SLIP)*(1-FEE)/(self.entry*(1+FEE))-1
                adverse=q.mid/self.entry_mid-1
                reason=("stop" if adverse<=-s.stop else "target" if estimated>=s.target else
                        "time" if t-self.opened>=s.hold_seconds else "thesis invalidated" if s.invalidated(h,s.market,self.entry_mid) else "")
                if reason:
                    self.exit_pending_at=t;self.exit_pending_reason=reason
        elif self.pending_at:
            # Signal was generated at a strictly earlier quote. Cancel on stale
            # signal, abnormally wide spread or insufficient displayed size.
            if t>self.pending_at:
                p=q.ask*(1+SLIP)
                notional=min(50.,self.cash*s.max_fraction)/(1+FEE)
                qty=notional/p
                if t-self.pending_at<=MAX_GAP and q.spread<.003 and notional>=5 and qty<=q.ask_size:
                    fee=notional*FEE
                    self.qty=qty;self.cash-=notional+fee;self.entry=p;self.entry_fee=fee
                    self.entry_mid=q.mid;self.opened=t;self.signal_at=self.pending_at
                    self.entries+=1;self.fees+=fee
                else:self.rejected_entries+=1
                self.pending_at=0
        elif s.signal(h,s.market):
            self.signals+=1
            if q.spread<.003:self.pending_at=t
            else:self.spread_blocks+=1
        eq=self.equity(q);self.peak=max(self.peak,eq);self.drawdown=max(self.drawdown,1-eq/self.peak)
        return fill

class Engine:
    def __init__(self,root,mode="public_quote_forward_paper"):
        if mode not in ("public_quote_forward_paper","synthetic_test"): raise ValueError("Invalid mode")
        self.root=Path(root);self.mode=mode
        # Separate DB to avoid mixing legacy four-family experiments with new cohort.
        # Preserve existing cloud.sqlite if it survives the deploy.
        self.db=sqlite3.connect(self.root/("hypotheses.sqlite" if mode=="public_quote_forward_paper" else "synthetic.sqlite"))
        self.db.executescript("""create table if not exists meta(key text primary key,value text);
        create table if not exists agents(id integer primary key,payload text not null);
        create table if not exists fills(agent integer,strategy text,market text,signal_at integer,opened integer,closed integer,entry real,exit real,quantity real,net real,fees real,reason text,primary key(agent,opened));
        create table if not exists history(t integer primary key,equity real not null);""")
        with self.db:
            self.db.execute("insert or ignore into meta values ('epoch',?)",(uuid.uuid4().hex,))
        self.epoch=self.db.execute("select value from meta where key='epoch'").fetchone()[0]
        saved={a.id:a for p, in self.db.execute("select payload from agents") for a in [Agent(**json.loads(p))]}
        self.agents=[]
        for i,s in enumerate(REGISTRY):
            a=saved.get(i,Agent(i,s.id))
            if a.family!=s.id: raise ValueError("Registry slot changed; use new cohort, not silent relabel")
            a.pending_at=0 # don't execute stale signals after restart
            self.agents.append(a)
        if set(saved)-set(range(len(REGISTRY))): raise ValueError("Registry removed an existing slot")
        self.last=self.db.execute("select coalesce(max(t),0) from history").fetchone()[0]
        self.events=self.db.execute("select count(*) from history").fetchone()[0]
        self.hist={m:deque(maxlen=120) for m in MARKETS}
        self.trade_history=deque(maxlen=100);self.last_trade_id=-1;self.forward_prints=0

    def reset_signals(self):
        for h in self.hist.values():h.clear()
        self.trade_history.clear()
        for a in self.agents:a.pending_at=0

    def process(self,t,quotes,trades=(),feed_error=""):
        if t<=self.last: return None
        if set(quotes)!=set(MARKETS): raise ValueError("Incomplete quote snapshot")
        if self.last and t-self.last>MAX_GAP:self.reset_signals()
        for m in MARKETS:self.hist[m].append(quotes[m])
        h={m:list(q) for m,q in self.hist.items()}
        # Deduplicate even if a replaying source supplies the same identifiers.
        fresh=[x for x in sorted(trades,key=lambda x:x.id) if x.id>self.last_trade_id and t-20<=x.timestamp<=t+2]
        fresh=list({x.id:x for x in fresh}.values())
        h["trade_previous"]=[x for x in self.trade_history if t-x.timestamp<=60]
        h["trade_new"]=fresh
        fills=[]
        # Stage state separately: transaction failure cannot advance memory/accounting.
        working=[Agent(**asdict(a)) for a in self.agents]
        for a in working:
            f=a.step(t,h,quotes[BY_ID[a.family].market])
            if f:fills.append(f)
        idle=CAPACITY-len(working)
        equity=sum(a.equity(quotes[BY_ID[a.family].market]) for a in working)+idle*START
        try:
            with self.db:
                self.db.executemany("insert into fills values (?,?,?,?,?,?,?,?,?,?,?,?)",fills)
                self.db.executemany("insert or replace into agents values (?,?)",[(a.id,json.dumps(asdict(a),allow_nan=False)) for a in working])
                self.db.execute("insert into history values (?,?)",(t,equity))
        except Exception:
            self.reset_signals()
            raise
        self.agents=working;self.last=t;self.events+=1
        if fresh:
            self.last_trade_id=fresh[-1].id;self.forward_prints+=len(fresh);self.trade_history.extend(fresh)
        month=datetime.fromtimestamp(t,timezone.utc).strftime("%Y-%m")
        begin=int(datetime.fromisoformat(month+"-01T00:00:00+00:00").timestamp())
        monthly=dict(self.db.execute("select agent,sum(net) from fills where closed>=? group by agent",(begin,)))
        rows=[]
        for a in working:
            s=BY_ID[a.family]
            rows.append(dict(asdict(a),market=s.market,hypothesis=s.hypothesis,data_requirements=s.data,
                             entry_rule=s.entry,exit_rule=s.exit,hold=s.hold_seconds,stop=s.stop,target=s.target,stop_basis="midquote adverse move",target_basis="estimated net return",
                             status="implemented",equity=a.equity(quotes[s.market]),monthly_realized=monthly.get(a.id,0.)))
        # Explicit dormant slots, not falsely counted as distinct strategies or trading agents.
        rows.extend(dict(id=i,family="unimplemented",status="reserved",market="-",cash=START,equity=START,qty=0.,trades=0,fees=0.,drawdown=0.,monthly_realized=0.) for i in range(len(rows),CAPACITY))
        report=dict(mode=self.mode,release=RELEASE,epoch=self.epoch,generated_at=time.time(),market_timestamp=t,
            timestamp_kind="local receipt",accounting_currency="GBP",month=month,agents=CAPACITY,
            implemented_strategies=len(working),reserved_agents=idle,evaluated_agents=len(working),
            forward_active_agents=sum(a.entries>0 for a in working) if self.mode=="public_quote_forward_paper" else 0,
            closed_strategy_count=sum(a.trades>0 for a in working),
            strategy_count_target=CAPACITY,research_equity=equity,main_equity=START,validated_agents=0,
            main_status="cash only — no validated candidates",events=self.events,
            closed_trades=sum(a.trades for a in working),open_positions=sum(bool(a.qty) for a in working),
            total_fees=sum(a.fees for a in working),signals=sum(a.signals for a in working),rejected_entries=sum(a.rejected_entries for a in working),spread_blocks=sum(a.spread_blocks for a in working),forward_trade_prints=self.forward_prints,trade_feed_error=feed_error,leaderboard=rows,
            equity_history=[dict(t=s,equity=e) for s,e in self.db.execute("select * from history order by t desc limit 500").fetchall()[::-1]],
            recent_trades=[dict(zip(("agent","strategy","market","signal_at","opened","closed","entry","exit","quantity","net","fees","reason"),r),side=1)
                          for r in self.db.execute("select * from fills order by closed desc,agent limit 200")],
            limitations=LIMITATIONS)
        name="forward-report.json" if self.mode=="public_quote_forward_paper" else "synthetic-report.json"
        p=self.root/name;tmp=p.with_suffix(".tmp");tmp.write_text(json.dumps(report,allow_nan=False));tmp.replace(p)
        return report

def run(root):
    engine=Engine(root);trade_feed=TradeFeed()
    print("SWARM",RELEASE,"registry",len(REGISTRY),"reserved",CAPACITY-len(REGISTRY),"epoch",engine.epoch,flush=True)
    while True:
        try:
            trades=trade_feed.poll()
            quotes=public_quotes()
            report=engine.process(int(time.time()),quotes,trades,trade_feed.error)
            if report and (report["events"]%15==1 or report["closed_trades"] and report["recent_trades"][0]["closed"]==report["market_timestamp"]):
                print("Paper quote cycles",report["events"],"closed",report["closed_trades"],"strategies",report["implemented_strategies"],"forward_active",report["forward_active_agents"],"signals",report["signals"],"rejected",report["rejected_entries"],"prints",report["forward_trade_prints"],"feed_error",report["trade_feed_error"] or "none",flush=True)
        except Exception as exc:
            print("Paper feed/engine error",type(exc).__name__,flush=True)
            engine.reset_signals()
            time.sleep(5)
        time.sleep(2)
