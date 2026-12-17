"""HUNGA SWARM independent hypothesis cohort, forward paper only."""
import json, math, sqlite3, time, urllib.request, uuid
from pathlib import Path
from datetime import datetime, timezone
from collections import deque
from dataclasses import dataclass, asdict
from strategies import BTC, ETH, SOL, XRP, ADA, DOT, MARKETS, Quote, Trade, REGISTRY, BASE_REGISTRY, STRUCTURAL_REGISTRY, SHADOW_REGISTRY, BY_ID, ALL_BY_ID, EVOLUTION_POOL, PROBE_ID, prepare_research
from passive_benchmark import SCHEMA as PASSIVE_SCHEMA, start as passive_start, due_exits as passive_exits, summary as passive_summary
from cost_gate import SCHEMA as COST_SCHEMA, estimates as cost_estimates, decide as cost_decide, COLD_COST_MAX, MARGIN
from probe_learning import SCHEMA as PROBE_SCHEMA, advance as probe_advance, validated_decide, balanced_probes, WINDOW as PROBE_WINDOW
from opportunity_clusters import group_fills, diversity_score, cluster_expectancy
from evolution import SCHEMA as EVOLUTION_SCHEMA, advance as evolution_advance
from wide_markets import Router, portable, parent, asset_for, COOLDOWN, MAX_AGE, MAX_GAP as WIDE_GAP

FEE=.004
SLIP=.0003
START=500.
CAPACITY=1000
MAX_GAP=20
RELEASE="evolution-v5-dev7"
LIMITATIONS=[
    "V5: compatible local-quote programs route over fresh online GBP/USD/EUR spot pairs; other programs retain their original market dependencies. No cost-qualified candidates or proven positive expectancy.",
    "Fast Kraken REST quotes for six GBP pairs plus 30-second wide survey snapshots; quote timestamps are local receipt. One preferred supported fiat pair per asset; same-snapshot FX only.",
    "Wide execution uses GBP-equivalent bid/ask with displayed FX depth and modeled extra fee/slippage per non-GBP leg. Converted signals include FX movement. Wide and fast cadence are not directly comparable.",
    "One queued entry per mechanism and market per 5-minute cooldown in each cohort; this reduces repeated events, not proof of statistical independence. Wide promotion disabled pending matched-market holdout.",
    "Spot long-only simulated next-quote entries and exits; no perpetual, leveraged or real orders.",
    "Assumed 0.4% taker fee and 0.03% additional slippage per side, plus quoted spread; not guaranteed live costs.",
    "Top-of-book displayed size is a cap, not a guarantee of fill. Agents do not compete for simulated liquidity.",
    "Free Render hosting can sleep; SQLite and reports are ephemeral and may reset on restart/redeploy.",
    "Funded registry has manually defined base rules and conditional challengers. Conditioned variants may overlap economically; structural uniqueness is not proof of independence or profitability.",
    "256 probes test a finite generated search space. Expanded promotions remain paused pending matched-market holdout; probe gains never transfer to funded slots.",
    "Tournament scores use net realized returns shrunk toward zero. Minimum evidence gates and monthly chronological holdout are research heuristics, not proof of statistical significance. The main portfolio stays in cash until a separate allocation implementation.",
]

def parse_quotes(raw):
    if raw.get("error"): raise ValueError("Kraken error")
    out={}
    for k,v in raw["result"].items():
        m={"XXBTZGBP":BTC,"XBTGBP":BTC,"BTCGBP":BTC,"XETHZGBP":ETH,"ETHGBP":ETH,"SOLGBP":SOL,"XXRPZGBP":XRP,"XRPGBP":XRP,"ADAGBP":ADA,"DOTGBP":DOT}.get(k)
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
        self.telemetry=dict(polls=0,rows=0,duplicates=0,seeded=0,too_old=0,future=0,fresh=0,last_receipt=None,newest_exchange_time=None,lag_seconds=None,cursor_unchanged=0,stale_reseeds=0)
    def poll(self):
        if time.monotonic()-self.last_poll<6:return []
        self.last_poll=time.monotonic()
        self.telemetry["polls"]+=1
        try:
            query="pair=XBTUSD&count=1000"+("&since="+self.cursor if self.cursor else "")
            with urllib.request.urlopen("https://api.kraken.com/0/public/Trades?"+query,timeout=5) as f:
                cursor,rows=parse_trades(json.load(f))
            now=time.time()
            first=self.cursor is None
            stats=self.telemetry;stats["rows"]+=len(rows);stats["last_receipt"]=now
            if rows:
                stats["newest_exchange_time"]=max(x.timestamp for x in rows)
                stats["lag_seconds"]=now-stats["newest_exchange_time"]
            stats["cursor_unchanged"]+=int(self.cursor==cursor)
            # A cursor that is minutes behind can keep paging old history
            # indefinitely. Re-anchor on the next normal poll, seed-only:
            # never count the skipped interval or the seed as forward flow.
            if rows and stats["lag_seconds"]>60:
                stats["stale_reseeds"]+=1
                stats["too_old"]+=len(rows)
                self.cursor=None
                self.error="stale_trade_feed_reseed"
                return []
            self.cursor=cursor;fresh=[]
            for x in rows:
                if x.id<=self.last_id:stats["duplicates"]+=1;continue
                self.last_id=x.id
                if first:stats["seeded"]+=1
                elif x.timestamp<max(self.start,now-20):stats["too_old"]+=1
                elif x.timestamp>now+2:stats["future"]+=1
                else:fresh.append(x)
            stats["fresh"]+=len(fresh)
            self.samples+=len(fresh);self.error=""
            return fresh
        except Exception as exc:
            self.error=type(exc).__name__;return []

def public_quotes():
    with urllib.request.urlopen("https://api.kraken.com/0/public/Ticker?pair=XBTGBP,ETHGBP,SOLGBP,XRPGBP,ADAGBP,DOTGBP",timeout=10) as f:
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
    pending_mid:float=0.
    last_evaluated_at:int=0
    last_action:str="not evaluated"
    last_rejection:str=""
    invalidated_entries:int=0
    estimated_roundtrip_cost_pct:float=0.
    cost_blocks:int=0
    cost_status:str=""
    signal_cost_move:float=None
    gross_edge_estimate_pct:float=None
    required_move_pct:float=None
    exit_pending_at:int=0
    exit_pending_reason:str=""
    trades:int=0
    entries:int=0
    wins:int=0
    losses:int=0
    fees:float=0.
    peak:float=START
    drawdown:float=0.
    realized:float=0.
    evaluated:int=0
    signals:int=0
    rejected_entries:int=0
    spread_blocks:int=0
    generation:int=0
    generation_trades_start:int=0
    generation_realized_start:float=0.
    generation_entries_start:int=0
    market_key:str=""
    market_symbol:str=""
    last_mark_bid:float=0.
    last_mark_at:int=0
    fee_rate:float=FEE
    slip_rate:float=SLIP
    entry_context:dict=None
    valuation_stale:bool=False

    def equity(self,q):
        # Conservative liquidation mark (estimated exit fee/slippage included).
        return self.cash+self.qty*(q.bid if q else self.last_mark_bid)*(1-self.slip_rate)*(1-self.fee_rate)

    def step(self,t,h,q,market=None,gap=MAX_GAP,allow_entry=True,context=None,cost_guard=None):
        s=ALL_BY_ID[self.family]
        m=market or s.market
        self.market_key=m
        self.market_symbol=(context or {}).get("symbol",m)
        self.last_mark_bid=q.bid;self.last_mark_at=t;self.valuation_stale=False
        if not self.qty and not self.pending_at:
            self.fee_rate=(context or {}).get("fee_rate",FEE)
            self.slip_rate=(context or {}).get("slippage",SLIP)
        fee_rate=self.fee_rate;slip=self.slip_rate
        fill=None
        self.evaluated+=1
        self.last_evaluated_at=t
        self.last_action="monitoring position" if self.qty else "evaluating"
        self.estimated_roundtrip_cost_pct=100*(1-q.bid*(1-slip)*(1-fee_rate)/(q.ask*(1+slip)*(1+fee_rate)))
        if self.qty:
            if self.exit_pending_at and t>self.exit_pending_at and q.bid_size>=self.qty:
                p=q.bid*(1-slip);fee=self.qty*p*fee_rate
                net=self.qty*(p-self.entry)-fee-self.entry_fee
                self.cash+=self.qty*p-fee;self.fees+=fee;self.trades+=1;self.realized+=net
                self.wins+=int(net>0);self.losses+=int(net<0)
                fill=(self.id,self.family,self.market_symbol,self.signal_at,self.opened,t,self.entry,p,self.qty,net,self.entry_fee+fee,self.exit_pending_reason)
                self.qty=0.;self.pending_at=0;self.pending_mid=0.;self.exit_pending_at=0;self.exit_pending_reason=""
                self.last_action="closed position"
            elif not self.exit_pending_at:
                estimated=q.bid*(1-slip)*(1-fee_rate)/(self.entry*(1+fee_rate))-1
                adverse=q.mid/self.entry_mid-1
                reason=("stop" if adverse<=-s.stop else "target" if estimated>=s.target else
                        "time" if t-self.opened>=s.hold_seconds else "thesis invalidated" if s.invalidated(h,m,self.entry_mid) else "")
                if reason:
                    self.exit_pending_at=t;self.exit_pending_reason=reason
                    self.last_action="exit queued"
        elif self.pending_at:
            # Signal was generated at a strictly earlier quote. Cancel on stale
            # signal, abnormally wide spread or insufficient displayed size.
            if t>self.pending_at:
                p=q.ask*(1+slip)
                notional=min(50.,self.cash*s.max_fraction)/(1+fee_rate)
                qty=notional/p
                # Reject a thesis which already failed before entering. Do not
                # require an impulse signal to repeat; it is an event, not a state.
                if t-self.pending_at>gap:
                    rejection="stale signal"
                elif self.pending_mid<=0:
                    rejection="missing signal reference"
                elif q.mid/self.pending_mid-1<=-s.stop or s.invalidated(h,m,self.pending_mid):
                    rejection="thesis invalidated before entry"
                    self.invalidated_entries+=1
                elif q.spread>=.003:
                    rejection="spread too wide"
                elif cost_guard is not None and not cost_guard():
                    rejection="cost gate: "+self.cost_status
                    self.cost_blocks+=1
                elif notional<5:
                    rejection="insufficient cash"
                elif qty>q.ask_size:
                    rejection="insufficient displayed ask depth"
                else:
                    rejection=""
                if not rejection:
                    fee=notional*fee_rate
                    self.qty=qty;self.cash-=notional+fee;self.entry=p;self.entry_fee=fee
                    self.entry_mid=q.mid;self.opened=t;self.signal_at=self.pending_at
                    self.entries+=1;self.fees+=fee;self.entry_context=context
                    self.last_action="opened unqualified paper experiment"
                    self.last_rejection=""
                else:
                    self.rejected_entries+=1
                    self.last_action="entry rejected"
                    self.last_rejection=rejection
                self.pending_at=0;self.pending_mid=0.
        elif s.signal(h,m):
            self.signals+=1
            if not allow_entry:
                self.last_action="correlated event suppressed";self.last_rejection="mechanism/market cooldown"
            elif q.spread<.003 and cost_guard is not None and not cost_guard():
                self.cost_blocks+=1;self.last_action="signal blocked";self.last_rejection="cost gate: "+self.cost_status
            elif q.spread<.003:
                self.pending_at=t;self.pending_mid=q.mid
                self.last_action="signal queued"
            else:
                self.spread_blocks+=1
                self.last_action="signal blocked";self.last_rejection="spread too wide"
        else:
            self.last_action="no matching entry signal"
        eq=self.equity(q);self.peak=max(self.peak,eq);self.drawdown=max(self.drawdown,1-eq/self.peak)
        return fill

class Engine:
    def __init__(self,root,mode="public_quote_forward_paper",expanded=False,cost_screen=False,probe_validation=False,structural=False):
        if structural and not (expanded and cost_screen and probe_validation):raise ValueError("Structural experiment requires expanded probe validation")
        if mode not in ("public_quote_forward_paper","synthetic_test"): raise ValueError("Invalid mode")
        self.root=Path(root);self.mode=mode;self.expanded=expanded;self.structural=structural;self.router=Router(structural);self.cost_screen=cost_screen;self.probe_validation=probe_validation;self.probe_learning={};self.forecasts={};self.forecast_at=None;self.cluster_report=None
        # Separate DB to avoid mixing legacy four-family experiments with new cohort.
        # Preserve existing cloud.sqlite if it survives the deploy.
        self.db=sqlite3.connect(self.root/(("hypotheses-v5-structural.sqlite" if mode=="public_quote_forward_paper" else "synthetic-structural.sqlite") if structural else ("hypotheses-v5-probe.sqlite" if mode=="public_quote_forward_paper" else "synthetic-probe.sqlite") if probe_validation else ("hypotheses-v5-cost.sqlite" if mode=="public_quote_forward_paper" else "synthetic-cost.sqlite") if cost_screen else (("hypotheses-v5-wide.sqlite" if expanded else "hypotheses-v5.sqlite") if mode=="public_quote_forward_paper" else ("synthetic-wide.sqlite" if expanded else "synthetic.sqlite"))))
        self.db.executescript("""create table if not exists meta(key text primary key,value text);
        create table if not exists agents(id integer primary key,payload text not null);
        create table if not exists fills(agent integer,strategy text,market text,signal_at integer,opened integer,closed integer,entry real,exit real,quantity real,net real,fees real,reason text,primary key(agent,opened));
        create table if not exists history(t integer primary key,equity real not null);
        create table if not exists tournament(month text primary key,payload text not null);
        create table if not exists shadow_hypotheses(id text primary key,observations integer not null);
        create index if not exists fills_closed_agent on fills(closed,agent);
        create table if not exists entry_gates(scope text,parent text,market text,t integer,primary key(scope,parent,market));
        create table if not exists wide_activity(market text primary key,symbol text,evaluations integer,last_eval integer,entries integer,closed integer);
        create table if not exists structural_probe_activity(strategy text,market text,evaluations integer,entries integer,primary key(strategy,market));
        create table if not exists wide_fill_context(agent integer,opened integer,entry_payload text,exit_payload text,primary key(agent,opened));""")
        self.db.executescript(EVOLUTION_SCHEMA)
        self.db.executescript(COST_SCHEMA)
        self.db.executescript(PROBE_SCHEMA)
        self.db.executescript(PASSIVE_SCHEMA)
        with self.db:
            self.db.execute("insert or ignore into meta values ('epoch',?)",(uuid.uuid4().hex,))
        self.epoch=self.db.execute("select value from meta where key='epoch'").fetchone()[0]
        saved={a.id:a for p, in self.db.execute("select payload from agents") for a in [Agent(**json.loads(p))]}
        self.agents=[]
        self.funded_registry=REGISTRY[:-len(STRUCTURAL_REGISTRY)]+STRUCTURAL_REGISTRY if structural else REGISTRY
        for i,s in enumerate(self.funded_registry):
            a=saved.get(i,Agent(i,s.id))
            if a.family!=s.id:
                prior=self.db.execute("select new_strategy from evolution_promotions where slot=? order by at desc limit 1",(i,)).fetchone()
                if not prior or prior[0]!=a.family or a.family not in ALL_BY_ID or s.kind!="conditional":
                    raise ValueError("Unaudited registry change")
            a.pending_at=0;a.pending_mid=0. # don't execute stale signals after restart
            self.agents.append(a)
        if set(saved)-set(range(len(REGISTRY))): raise ValueError("Registry removed an existing slot")
        self.probes=[]
        with self.db:
            if not self.db.execute("select count(*) from evolution_probes").fetchone()[0]:
                self.db.executemany("insert into evolution_probes values (?,?,1)",
                    [(s.id,json.dumps(asdict(self.make_probe(s)))) for s in ((list(STRUCTURAL_REGISTRY)+balanced_probes(EVOLUTION_POOL,len(SHADOW_REGISTRY)-len(STRUCTURAL_REGISTRY))) if structural else balanced_probes(EVOLUTION_POOL,len(SHADOW_REGISTRY)) if probe_validation else SHADOW_REGISTRY)])
        for strategy,payload in self.db.execute("select strategy,payload from evolution_probes where active=1"):
            a=Agent(**json.loads(payload));a.pending_at=0;a.pending_mid=0.
            if a.family!=strategy or PROBE_ID.get(strategy)!=a.id:raise ValueError("Invalid probe ledger identity")
            self.probes.append(a)
        funded_ids={a.family for a in self.agents};probe_ids={a.family for a in self.probes}
        overlap={s.id for s in STRUCTURAL_REGISTRY} if structural else set()
        if len(self.probes)!=len(SHADOW_REGISTRY) or len(funded_ids)!=len(self.agents) or len(probe_ids)!=len(self.probes) or funded_ids&probe_ids!=overlap:
            raise ValueError("Duplicate or missing funded/probe program")
        self.last=self.db.execute("select coalesce(max(t),0) from history").fetchone()[0]
        self.events=self.db.execute("select count(*) from history").fetchone()[0]
        self.hist={m:deque(maxlen=120) for m in MARKETS}
        self.trade_history=deque(maxlen=100);self.last_trade_id=-1;self.forward_prints=0
        self.tournament_month=None;self.tournament={}
        self.structural_activity={(s,m):(n,k) for s,m,n,k in self.db.execute("select * from structural_probe_activity")}
        self.shadow_counts=dict(self.db.execute("select id,observations from shadow_hypotheses"))
        self.cooldowns={(scope,p,m):t for scope,p,m,t in self.db.execute("select * from entry_gates")}
        self.router.last=int(self.db.execute("select coalesce((select value from meta where key='wide_last'),0)").fetchone()[0])
        for a in self.agents+self.probes:
            if expanded and portable(ALL_BY_ID[a.family]) and a.qty:
                a.valuation_stale=True;a.exit_pending_at=max(1,self.last);a.exit_pending_reason="restart; await fresh market quote"

    @staticmethod
    def make_probe(s):return Agent(PROBE_ID[s.id],s.id)

    def reset_signals(self,include_wide=False):
        for h in self.hist.values():h.clear()
        self.trade_history.clear()
        for a in self.agents+self.probes:
            if include_wide or not self.expanded or not portable(ALL_BY_ID[a.family]):a.pending_at=0;a.pending_mid=0.

    def monthly_tournament(self,month):
        if self.tournament_month==month:return self.tournament
        import calendar
        from datetime import timedelta
        saved=self.db.execute("select payload from tournament where month=?",(month,)).fetchone()
        if saved:
            self.tournament_month=month;self.tournament=json.loads(saved[0]);return self.tournament
        current=datetime.fromisoformat(month+"-01T00:00:00+00:00")
        previous=(current-timedelta(days=1)).strftime("%Y-%m")
        start=int(datetime.fromisoformat(previous+"-01T00:00:00+00:00").timestamp())
        end=int(current.timestamp())
        count_days=self.db.execute("select count(distinct date(t,'unixepoch')) from history where t>=? and t<?",(start,end)).fetchone()[0]
        # Candidate selection uses only closed trades in the preceding month.
        # Require at least 20 observed UTC days (not uptime), 30 fills, and five
        # separate trading days. Never backfill selection after seeing holdout.
        coverage_ok=count_days>=20
        stats=self.db.execute("select agent,strategy,count(*),sum(net),count(distinct date(closed,'unixepoch')) from fills where opened>=? and closed>=? and closed<? group by agent,strategy",(start,start,end)).fetchall()
        current_families={a.id:a.family for a in self.agents}
        selected_strategies={str(a):s for a,s,n,p,d in stats if coverage_ok and n>=30 and p>0 and d>=5 and current_families.get(a)==s}
        selected=sorted(int(a) for a in selected_strategies)
        old=self.db.execute("select payload from tournament where month=?",(previous,)).fetchone()
        old_selected=json.loads(old[0]).get("selected_strategies",{}) if old else {}
        passed_strategies={str(a):s for a,s,n,p,d in stats if coverage_ok and old_selected.get(str(a))==s and current_families.get(a)==s and n>=30 and p>0 and d>=5}
        passed=sorted(int(a) for a in passed_strategies)
        result={"month":month,"training_month":previous,"training_observed_days":count_days,"coverage_ok":coverage_ok,
                "selected":selected,"selected_strategies":selected_strategies,"passed_previous_holdout":passed,"passed_strategies":passed_strategies,
                "minimum_closed_trades":30,"minimum_trading_days":5,"minimum_observed_days":20,
                "status":"frozen candidate cohort" if selected else "insufficient prior evidence","main_allocation":"not implemented; cash only"}
        with self.db:self.db.execute("insert into tournament values (?,?)",(month,json.dumps(result)))
        self.tournament_month=month;self.tournament=result;return result

    def routed_step(self,a,t,h,quotes,scope,new_wide,claimed,gates,activity,audit,cost_rows,probe_rows,baseline_starts,struct_activity):
        s=ALL_BY_ID[a.family];wide=self.expanded and portable(s)
        if wide:
            if not new_wide:
                if not self.router.rows or (a.last_mark_at and t-a.last_mark_at>MAX_AGE):
                    a.pending_at=0;a.pending_mid=0.;a.valuation_stale=bool(a.qty)
                    if a.qty and not a.exit_pending_at:a.exit_pending_at=t;a.exit_pending_reason="wide market unavailable"
                    a.last_action="wide feed unavailable; waiting"
                return None
            def eligible(row):
                if self.probe_validation:
                    return validated_decide(row["quote"],row["fee_rate"],row["slippage"],(parent(s),"wide",row["fee_rate"]),self.probe_learning,scope=="probe",self.router.last)[0]
                forecast=self.forecasts.get((parent(s),"wide",row["fee_rate"]))
                return cost_decide(row["quote"],row["fee_rate"],row["slippage"],forecast,scope=="probe")[0]
            def priority(m):
                n,k=self.structural_activity.get((s.id,m),(0,0))
                return k,n
            m=self.router.market_for(s,a,scope,claimed,gates,eligible if self.cost_screen else None,priority if self.structural and scope=="probe" and s in STRUCTURAL_REGISTRY else None)
            if m is None:
                a.pending_at=0;a.pending_mid=0.;a.valuation_stale=bool(a.qty)
                if a.qty and not a.exit_pending_at:a.exit_pending_at=t;a.exit_pending_reason="selected market unavailable"
                a.last_action="selected market unavailable"
                return None
            row=self.router.rows[m];env=self.router.context[m];q=row["quote"];ts=self.router.last
            ctx={k:v for k,v in row.items() if k!="quote"}
        else:
            m=s.market;env=h;q=quotes[m];ts=t;ctx=None
        key=(scope,parent(s),asset_for((ctx or {}).get("symbol",m)))
        allow=not self.expanded or (key not in claimed and ts-gates.get(key,-COOLDOWN)>=COOLDOWN)
        if wide and a.qty and a.last_mark_at and ts-a.last_mark_at>WIDE_GAP and not a.exit_pending_at:
            a.exit_pending_at=ts;a.exit_pending_reason="gap; exit on next fresh quote"
        before=a.pending_at;entries=a.entries
        cadence="wide" if wide else "fast"
        def guard():
            forecast=self.forecasts.get((parent(s),cadence,a.fee_rate))
            if self.probe_validation:
                allowed,status,cost,edge=validated_decide(q,a.fee_rate,a.slip_rate,(parent(s),cadence,a.fee_rate),self.probe_learning,scope=="probe",ts)
            else:
                allowed,status,cost=cost_decide(q,a.fee_rate,a.slip_rate,forecast,scope=="probe")
                edge=forecast["estimate"] if forecast else None
            if not a.pending_at:a.signal_cost_move=cost
            a.cost_status=status;a.required_move_pct=100*cost
            a.gross_edge_estimate_pct=100*edge if edge is not None else None
            return allowed
        entry_mid=a.entry_mid
        f=a.step(ts,env,q,m,WIDE_GAP if wide else MAX_GAP,allow,ctx,guard if self.cost_screen else None)
        if self.structural and scope=="probe" and s in STRUCTURAL_REGISTRY:
            struct_activity.append((s.id,m,1,a.entries-entries))
            if a.entries>entries:baseline_starts.append(passive_start(a,s.id,s.hold_seconds))
        if f and self.probe_validation and scope=="probe" and entry_mid>0 and a.signal_cost_move is not None:
            probe_rows.append((a.id,f[4],f[5],f[3],parent(s),key[2],cadence,a.fee_rate,q.mid/entry_mid-1,f[9]/(f[6]*f[8]),a.signal_cost_move))
        if f and self.cost_screen and entry_mid>0:
            cost_rows.append((scope,a.id,f[4],f[5],f[3],parent(s),key[2],cadence,a.fee_rate,q.mid/entry_mid-1))
        if self.expanded and not before and a.pending_at:
            gates[key]=ts;claimed.add(key)
        if wide:
            if scope=="funded":activity.append((m,row["symbol"],1,ts,a.entries-entries,int(f is not None)))
            if f:audit.append((a.id,f[4],json.dumps(a.entry_context),json.dumps(ctx)))
        return f

    def process(self,t,quotes,trades=(),feed_error="",broad_report=None,trade_feed_stats=None):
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
        prepare_research(h)
        shadow_hits=[a.family for a in self.probes if not (self.structural and portable(ALL_BY_ID[a.family])) and ALL_BY_ID[a.family].signal(h,ALL_BY_ID[a.family].market)]
        fills=[];probe_fills=[];activity=[];audit=[];cost_rows=[];probe_rows=[];baseline_starts=[];struct_activity=[]
        if self.probe_validation and self.probe_learning.get("window")!=t//PROBE_WINDOW*PROBE_WINDOW:
            self.probe_learning=probe_advance(self.db,t)
        if self.cost_screen and not self.probe_validation and (self.forecast_at is None or t-self.forecast_at>=30):
            self.forecasts=cost_estimates(self.db,t);self.forecast_at=t
        working=[Agent(**asdict(a)) for a in self.agents]
        probes=[Agent(**asdict(a)) for a in self.probes]
        gates=dict(self.cooldowns);prior_wide=self.router.last
        keep={a.market_key for a in working+probes if a.qty or a.pending_at}
        if self.structural:keep.update(x[0] for x in self.db.execute("select distinct market_key from passive_benchmarks where closed is null"))
        new_wide=self.router.ingest(broad_report,t,keep) if self.expanded else False
        baseline_closes=passive_exits(self.db,self.router.rows,self.router.last) if self.structural and new_wide else []
        claimed={(scope,parent(ALL_BY_ID[a.family]),asset_for(a.market_symbol or ALL_BY_ID[a.family].market))
                 for scope,group in (("funded",working),("probe",probes)) for a in group if a.qty or a.pending_at}
        for scope,group,results in (("funded",working,fills),("probe",probes,probe_fills)):
            # Rotate priority; don't always award a correlated event to the lowest slot.
            offset=(t//2)%len(group)
            for a in group[offset:]+group[:offset] if self.expanded else group:
                before_signals=a.signals
                f=self.routed_step(a,t,h,quotes,scope,new_wide,claimed,gates,activity,audit,cost_rows,probe_rows,baseline_starts,struct_activity)
                if self.structural and scope=="probe" and portable(ALL_BY_ID[a.family]) and a.signals>before_signals:shadow_hits.append(a.family)
                if f:results.append(f)
        idle=CAPACITY-len(working)
        def mark(a):
            return a.equity(None if self.expanded and portable(ALL_BY_ID[a.family]) else quotes[ALL_BY_ID[a.family].market])
        equity=sum(map(mark,working))+idle*START
        try:
            with self.db:
                self.db.executemany("insert into fills values (?,?,?,?,?,?,?,?,?,?,?,?)",fills)
                self.db.execute("insert into history values (?,?)",(t,equity))
                self.db.executemany("insert into probe_fills values (?,?,?,?,?,?,?,?,?,?,?,?)",probe_fills)
                self.db.executemany("insert into cost_observations values (?,?,?,?,?,?,?,?,?,?)",cost_rows)
                self.db.executemany("insert into probe_learning_samples values (?,?,?,?,?,?,?,?,?,?,?)",probe_rows)
                self.db.executemany("insert into passive_benchmarks values (?,?,?,?,?,?,?,?,?,?,?,?,?)",baseline_starts)
                self.db.executemany("update passive_benchmarks set closed=?,net=? where agent=? and opened=?",baseline_closes)
                self.db.executemany("insert into structural_probe_activity values (?,?,?,?) on conflict(strategy,market) do update set evaluations=evaluations+excluded.evaluations,entries=entries+excluded.entries",struct_activity)
                if self.expanded:
                    evolution={"nominations":[],"promotions":[],"dismissed":[],"status":"paused pending matched-market holdout"}
                    self.db.executemany("insert or replace into entry_gates values (?,?,?,?)",[(sc,p,m,ts) for (sc,p,m),ts in gates.items() if self.cooldowns.get((sc,p,m))!=ts])
                    self.db.executemany("insert into wide_activity values (?,?,?,?,?,?) on conflict(market) do update set evaluations=evaluations+excluded.evaluations,last_eval=excluded.last_eval,entries=entries+excluded.entries,closed=closed+excluded.closed",activity)
                    self.db.executemany("insert into wide_fill_context values (?,?,?,?)",audit)
                    self.db.execute("insert or replace into meta values ('wide_last',?)",(str(self.router.last),))
                else:
                    evolution,probes=evolution_advance(self.db,t,working,probes,EVOLUTION_POOL,ALL_BY_ID,self.make_probe)
                self.db.executemany("insert or replace into evolution_probes values (?,?,1)",[(a.family,json.dumps(asdict(a),allow_nan=False)) for a in probes])
                self.db.executemany("insert or replace into agents values (?,?)",[(a.id,json.dumps(asdict(a),allow_nan=False)) for a in working])
                self.db.executemany("insert into shadow_hypotheses values (?,1) on conflict(id) do update set observations=observations+1",[(x,) for x in shadow_hits])
        except Exception:
            self.router=Router(self.structural);self.router.last=prior_wide
            self.reset_signals(include_wide=True)
            raise
        self.agents=working;self.probes=probes;self.cooldowns=gates;self.last=t;self.events+=1
        for s,m,n,k in struct_activity:
            old=self.structural_activity.get((s,m),(0,0));self.structural_activity[(s,m)]=(old[0]+n,old[1]+k)
        for x in shadow_hits:self.shadow_counts[x]=self.shadow_counts.get(x,0)+1
        if fresh:
            self.last_trade_id=fresh[-1].id;self.forward_prints+=len(fresh);self.trade_history.extend(fresh)
        month=datetime.fromtimestamp(t,timezone.utc).strftime("%Y-%m")
        begin=int(datetime.fromisoformat(month+"-01T00:00:00+00:00").timestamp())
        tournament=self.monthly_tournament(month)
        monthly=dict(self.db.execute("select agent,sum(net) from fills where closed>=? group by agent",(begin,)))
        rows=[]
        for a in working:
            s=ALL_BY_ID[a.family]
            current_trades=a.trades-a.generation_trades_start
            current_net=a.realized-a.generation_realized_start
            rows.append(dict(asdict(a),market=a.market_symbol or s.market,market_scope="wide" if self.expanded and portable(s) else "fixed",hypothesis=s.hypothesis,data_requirements=s.data,
                             entry_rule=s.entry,exit_rule=s.exit,hold=s.hold_seconds,stop=s.stop,target=s.target,stop_basis="midquote adverse move",target_basis="estimated net return",
                             status="implemented",cost_qualification="unqualified research; no forecast validated",strategy_kind=s.kind,base_id=s.base_id or s.id,conditions=list(s.conditions),
                             current_trades=current_trades,current_realized=current_net,current_entries=a.entries-a.generation_entries_start,
                             competition_score=current_net/(current_trades+20),evidence_status="sample ready" if current_trades>=20 else "collecting evidence",
                             holdout_status="holdout passed" if tournament.get("passed_strategies",{}).get(str(a.id))==a.family else "frozen holdout" if tournament.get("selected_strategies",{}).get(str(a.id))==a.family else "research",
                             equity=mark(a),monthly_realized=monthly.get(a.id,0.)))
        # Rank by closed, fee-adjusted P&L per trade with shrinkage toward zero.
        # A score improves only through actual results; sparse / untested agents
        # are separated from the evidence-qualified leaderboard.
        ordered=sorted(rows,key=lambda x:(x["current_trades"]>=20,x["competition_score"],x["current_realized"],-x["id"]),reverse=True)
        for rank,row in enumerate(ordered,1):row["competition_rank"]=rank
        # Explicit dormant slots if registry size ever falls below CAPACITY.
        rows.extend(dict(id=i,family="unimplemented",status="reserved",market="-",cash=START,equity=START,qty=0.,trades=0,fees=0.,drawdown=0.,monthly_realized=0.) for i in range(len(rows),CAPACITY))
        promotion_count=self.db.execute("select count(*) from evolution_promotions").fetchone()[0]
        recent_promotions=[dict(slot=row[0],at=row[1],old=row[2],new=row[3]) for row in self.db.execute("select slot,at,old_strategy,new_strategy from evolution_promotions order by at desc limit 20")]
        probe_leaders=sorted(probes,key=lambda a:(a.trades>=20,a.realized/(a.trades+20),a.realized),reverse=True)
        evolution_report=dict(evolution,total_promotions=promotion_count,recent_promotions=recent_promotions,
              active_probes=len(probes),pool_size=len(EVOLUTION_POOL),tested_probe_programs=self.db.execute("select count(*) from evolution_probes").fetchone()[0],
              probe_forward_active=sum(a.entries>0 for a in probes) if self.mode=="public_quote_forward_paper" else 0,
              probe_open_positions=sum(bool(a.qty) for a in probes),
              probe_closed_trades=self.db.execute("select count(*) from probe_fills").fetchone()[0],
              probe_realized=self.db.execute("select coalesce(sum(net),0) from probe_fills").fetchone()[0],
              probe_leaders=[dict(strategy=a.family,net=a.realized,trades=a.trades,equity=mark(a)) for a in probe_leaders[:10]])
        # Preserve per-account fills; count correlated events separately in the report window.
        recent=[]
        clusters=set()
        for raw in self.db.execute("select * from fills order by closed desc,agent limit 200"):
            f=dict(zip(("agent","strategy","market","signal_at","opened","closed","entry","exit","quantity","net","fees","reason"),raw),side=1)
            identity=ALL_BY_ID[f["strategy"]]
            f.update(gross_execution_pnl=f["net"]+f["fees"],hold_seconds=f["closed"]-f["opened"],base_id=identity.base_id or identity.id,
                     thesis=identity.hypothesis,entry_rule=identity.entry,exit_rule=identity.exit)
            clusters.add((f["base_id"],f["market"],f["signal_at"]))
            recent.append(f)
        probe_recent=[]
        for raw in self.db.execute("select * from probe_fills order by closed desc,agent limit 200"):
            f=dict(zip(("agent","strategy","market","signal_at","opened","closed","entry","exit","quantity","net","fees","reason"),raw),side=1)
            identity=ALL_BY_ID[f["strategy"]]
            f.update(gross_execution_pnl=f["net"]+f["fees"],hold_seconds=f["closed"]-f["opened"],base_id=identity.base_id or identity.id,thesis=identity.hypothesis,entry_rule=identity.entry,exit_rule=identity.exit)
            probe_recent.append(f)
        probe_stats=self.db.execute("select count(*),coalesce(sum(net>0),0),coalesce(sum(net<0),0),coalesce(sum(fees),0) from probe_fills").fetchone()
        probe_view=dict(closed=probe_stats[0],wins=probe_stats[1],losses=probe_stats[2],closed_fees=probe_stats[3],
            realized=evolution_report["probe_realized"],open_positions=[dict(id=a.id,strategy=a.family,market=a.market_symbol or ALL_BY_ID[a.family].market,entry=a.entry,quantity=a.qty,unrealized=mark(a)-START-a.realized,stale=a.valuation_stale) for a in probes if a.qty],recent_trades=probe_recent)
        wide_activity=[dict(zip(("market","symbol","evaluations","last_eval","entries","closed"),x)) for x in self.db.execute("select * from wide_activity order by market")]
        expanded_report=dict(self.router.stats,enabled=self.expanded,portable_funded=sum(portable(ALL_BY_ID[a.family]) for a in working) if self.expanded else 0,
            portable_probes=sum(portable(ALL_BY_ID[a.family]) for a in probes) if self.expanded else 0,
            evaluated_pairs=len(wide_activity),distinct_evaluated_assets=len({asset_for(x["symbol"]) for x in wide_activity}),evaluated_pairs_this_cycle=sum(x["last_eval"]==self.router.last for x in wide_activity) if self.router.rows else 0,
            fresh_snapshot=self.router.last,stale_positions=sum(a.valuation_stale and bool(a.qty) for a in working),
            activity=wide_activity,cooldown_seconds=COOLDOWN)
        if self.cluster_report is None or t-self.cluster_report["as_of"]>=30:
            sample=self.db.execute("select agent,strategy,market,opened,net from fills where closed>=? and closed<=? order by closed desc,agent limit 50001",(t-86400,t)).fetchall()
            truncated=len(sample)>50000
            cl=group_fills([dict(zip(("agent","strategy","market","opened","net"),x),side=1) for x in sample[:50000]])
            cross={}
            for k,v in cl.items():cross.setdefault(k[1:],[]).extend(v)
            self.cluster_report=dict(as_of=t,window_seconds=86400,truncated=truncated,diversity=diversity_score(cl),expectancy=cluster_expectancy(cl),cross_family_expectancy=cluster_expectancy(cross))
        cost_report=dict(enabled=self.cost_screen,cold_max_pct=100*COLD_COST_MAX,margin_pct=100*MARGIN,blocked=sum(a.cost_blocks for a in working),calibrated_groups=len(self.probe_learning.get("forecasts",{})) if self.probe_validation else len(self.forecasts),forecast_as_of=self.probe_learning.get("frozen_at") if self.probe_validation else self.forecast_at,observation_count=self.db.execute("select count(*) from cost_observations").fetchone()[0])
        structural_report=dict(enabled=self.structural,new_hypotheses=len(STRUCTURAL_REGISTRY) if self.structural else 0,
            funded_base_rules=len(BASE_REGISTRY)+(len(STRUCTURAL_REGISTRY) if self.structural else 0),
            probe_evaluated_pairs=len({m for s,m in self.structural_activity}),
            funded_new_forward_active=sum(a.entries>0 for a in working if ALL_BY_ID[a.family] in STRUCTURAL_REGISTRY) if self.structural and self.mode=="public_quote_forward_paper" else 0,
            new_forward_active=sum(a.entries>0 for a in probes if ALL_BY_ID[a.family] in STRUCTURAL_REGISTRY) if self.structural and self.mode=="public_quote_forward_paper" else 0,
            programs=[dict(id=a.family,market=a.market_symbol,evaluations=a.evaluated,entries=a.entries,closed=a.trades,realized=a.realized,fees=a.fees,open=bool(a.qty),last_action=a.last_action) for a in probes if ALL_BY_ID[a.family] in STRUCTURAL_REGISTRY],
            passive=passive_summary(self.db) if self.structural else {})
        report=dict(probe_view=probe_view,structural_research=structural_report,probe_learning=dict(self.probe_learning,enabled=self.probe_validation,observations=self.db.execute("select count(*) from probe_learning_samples").fetchone()[0]),opportunity_audit=self.cluster_report,cost_gate=cost_report,mode=self.mode,release=RELEASE,epoch=self.epoch,generated_at=time.time(),market_timestamp=t,
            timestamp_kind="local receipt",accounting_currency="GBP",month=month,agents=CAPACITY,
            implemented_strategies=len(working),base_mechanisms=len(BASE_REGISTRY)+(len(STRUCTURAL_REGISTRY) if self.structural else 0),conditional_challengers=len(working)-len(BASE_REGISTRY)-(len(STRUCTURAL_REGISTRY) if self.structural else 0),reserved_agents=idle,evaluated_agents=sum(a.last_evaluated_at>0 and t-a.last_evaluated_at<=MAX_AGE for a in working) if self.expanded else len(working),markets=sorted(set(MARKETS)|{x["symbol"] for x in wide_activity}),market_expansion=expanded_report,tournament=tournament,competition_evidence_ready=sum(a.trades-a.generation_trades_start>=20 for a in working),evolution=evolution_report,shadow_candidates=len(probes),shadow_observed_candidates=len(self.shadow_counts),shadow_signal_observations=sum(self.shadow_counts.values()),shadow_leaders=[dict(id=s.id,base=s.base_id,hypothesis=s.hypothesis,observations=self.shadow_counts.get(s.id,0)) for s in sorted((ALL_BY_ID[a.family] for a in probes),key=lambda x:(-self.shadow_counts.get(x.id,0),x.id))[:10]],competition_leaders=[dict(id=x["id"],strategy=x["family"],score=x["competition_score"],realized=x["current_realized"],trades=x["current_trades"],evidence_status=x["evidence_status"]) for x in ordered[:10]],
            forward_active_agents=sum(a.entries>0 for a in working) if self.mode=="public_quote_forward_paper" else 0,
            current_strategy_forward_active=sum(a.entries>a.generation_entries_start for a in working) if self.mode=="public_quote_forward_paper" else 0,
            closed_strategy_count=sum(a.trades>0 for a in working),
            strategy_count_target=CAPACITY,research_equity=equity,main_equity=START,validated_agents=sum(x.get("holdout_status")=="holdout passed" for x in rows),
            main_status="cash only — allocation not implemented",events=self.events,
            closed_trades=sum(a.trades for a in working),open_positions=sum(bool(a.qty) for a in working),
            total_fees=sum(a.fees for a in working),signals=sum(a.signals for a in working),rejected_entries=sum(a.rejected_entries for a in working),spread_blocks=sum(a.spread_blocks for a in working),forward_trade_prints=self.forward_prints,trade_feed_error=feed_error,trade_feed_stats=trade_feed_stats or {},leaderboard=rows,
            equity_history=[dict(t=s,equity=e) for s,e in self.db.execute("select * from history order by t desc limit 500").fetchall()[::-1]],
            recent_trades=recent,recent_trade_event_clusters=len(clusters),recent_trade_window_count=len(recent),
            invalidated_entries=sum(a.invalidated_entries for a in working),
            qualified_candidates=0,unqualified_research_only=True,
            limitations=LIMITATIONS+(["Dev5 funded cold-start cost budget 1.2% break-even move; probes exempt. After 20 cluster observations spanning two hours, historical fee/cadence/parent mid-return heuristic must exceed current break-even plus 0.15 percentage points. Not a calibrated or validated forecast."] if self.cost_screen and not self.probe_validation else ["Funded entries require two sequential completed probe-only validation windows. No qualification at startup. Group-level evidence; probes remain biased by their own signals. Dev7 adds same-entry passive comparisons for four new mechanisms; random-entry baseline pending."] if self.probe_validation else []))
        name="forward-report.json" if self.mode=="public_quote_forward_paper" else "synthetic-report.json"
        p=self.root/name;tmp=p.with_suffix(".tmp");tmp.write_text(json.dumps(report,allow_nan=False));tmp.replace(p)
        return report

def run(root):
    engine=Engine(root,expanded=True,cost_screen=True,probe_validation=True,structural=True);trade_feed=TradeFeed()
    print("SWARM",RELEASE,"registry",len(REGISTRY),"reserved",CAPACITY-len(REGISTRY),"epoch",engine.epoch,flush=True)
    while True:
        try:
            trades=trade_feed.poll()
            quotes=public_quotes()
            try:broad=json.loads((Path(root)/"market-coverage-report.json").read_text())
            except (OSError,ValueError):broad=None
            report=engine.process(int(time.time()),quotes,trades,trade_feed.error,broad,dict(trade_feed.telemetry))
            if report and (report["events"]%15==1 or report["closed_trades"] and report["recent_trades"][0]["closed"]==report["market_timestamp"]):
                print("Paper quote cycles",report["events"],"closed",report["closed_trades"],"strategies",report["implemented_strategies"],"forward_active",report["forward_active_agents"],"signals",report["signals"],"rejected",report["rejected_entries"],"prints",report["forward_trade_prints"],"probe_closed",report["evolution"]["probe_closed_trades"],"promotions",report["evolution"]["total_promotions"],"equity",round(report["research_equity"],4),"net_pnl",round(report["research_equity"]-CAPACITY*START,4),"fees",round(report["total_fees"],4),"epoch",report["epoch"],"feed_error",report["trade_feed_error"] or "none",flush=True)
        except Exception as exc:
            print("Paper feed/engine error",type(exc).__name__,flush=True)
            engine.reset_signals()
            time.sleep(5)
        time.sleep(2)
