"""Market-wide, unitless shadow research; strictly paper-only.

Evaluates three predeclared hypotheses per observed eligible market. Results are
normalized returns in each pair's quote currency, NOT GBP portfolio P&L or
independent evidence. No orders or funding. A price-amplitude screen is not
a forecast or evidence of an edge.
"""
import json
import math
import sqlite3
from collections import defaultdict
from statistics import median
from pathlib import Path

FEE=.004
SLIP=.0003
MAX_GAP=90
MAX_HOLD=600
HISTORY_SECONDS=360
RETENTION_SECONDS=86400
NAMES=("momentum-continuation","selloff-rebound","liquidity-replenishment")
RESEARCH_VERSION="broad-v5-dev3-contiguous"


def flat_cost(bid,ask):
    return 1-bid*(1-SLIP)*(1-FEE)/(ask*(1+SLIP)*(1+FEE))


def event(name,prices,cost,quotes=None):
    """Return the structural invalidation level only for a fresh event."""
    if len(prices)<6:
        return None
    p=prices[-6:]
    if name==NAMES[0]:
        if p[-1]/p[0]-1>=max(.012,2*cost) and p[-3]<p[-2]<p[-1]:
            return p[-2]
    elif name==NAMES[1]:
        trough=min(p[1:-1])
        if 1-trough/p[0]>=max(.012,2*cost) and p[-1]/trough-1>=.004 and p[-1]<p[0]:
            return trough
    elif name==NAMES[2] and quotes and len(quotes)>=6:
        # Different mechanism: quote spread shock followed by visible bid-depth
        # replenishment, not a directional return/price-amplitude screen.
        q=quotes[-6:]
        spreads=[(a-b)/((a+b)/2) for b,a,bs,az in q]
        baseline=median(spreads[:3]);shock=max(spreads[3:5])
        bid,ask,bs,az=q[-1]
        if (shock>=max(.002,3*baseline) and spreads[-1]<=min(.0012,shock/2)
                and bs/az>=2 and bs>=1.5*median(x[2] for x in q[:3])):
            return min(p)
    return None


def new_state():
    return {"evaluations":0,"signals":0,"rejects":0,"last_eval":0,"action":"waiting",
            "was_signal":False,"pending":None,"position":None,"closed":0,"rejection_reasons":{},
            "no_signal":0,"warmup":0,"unavailable":0}


class BroadResearch:
    def __init__(self,root):
        self.root=Path(root)
        self.db=sqlite3.connect(self.root/"market-research-v5.sqlite")
        self.db.executescript("""
          create table if not exists observations(t integer,market text,bid real,ask real,
            bid_size real,ask_size real,primary key(market,t));
          create index if not exists obs_t on observations(t);
          create table if not exists survey_cycles(t integer primary key, eligible_pairs integer not null,
            observed_pairs integer not null, discovered_pairs integer not null, source_error text not null);
          create table if not exists states(market text,hypothesis text,payload text,primary key(market,hypothesis));
          create table if not exists outcomes(market text,hypothesis text,signal_at integer,opened integer,
            closed integer,entry real,exit real,net_return real,fees_return real,reason text,
            version text not null default 'broad-v5-dev2',primary key(market,hypothesis,opened));
          create table if not exists metadata(key text primary key,value integer);
        """)
        if "version" not in {x[1] for x in self.db.execute("pragma table_info(outcomes)")}:
            self.db.execute("alter table outcomes add column version text not null default 'broad-v5-dev2'")
            self.db.commit()
        self.last=self.db.execute("select coalesce((select value from metadata where key='last'),0)").fetchone()[0]
        self.states={(m,h):{**new_state(),**json.loads(p)} for m,h,p in self.db.execute("select market,hypothesis,payload from states")}
        self.journal_start=self.db.execute("select min(t) from survey_cycles").fetchone()[0]
        # Prevent dev2 pending events from filling against unjournaled input.
        if self.journal_start is None:
            for s in self.states.values():
                if s["pending"]:
                    s["pending"]=None
                    s["rejects"]+=1
                    s["rejection_reasons"]["pre-journal pending discarded"]=1
                s["was_signal"]=False
                if s["position"] and not s["position"]["exit_reason"]:
                    s["position"]["exit_reason"]="pre-journal state; exit on observed quote"

    @staticmethod
    def reject(s,reason):
        s["rejects"]+=1
        reasons=s["rejection_reasons"]
        reasons[reason]=reasons.get(reason,0)+1
        s["action"]=reason

    def process(self,report,summarize=True):
        t=report["observed_at"]
        if t<=self.last:
            return self.summary() if summarize else None
        rows={r["id"]:r for r in report["pairs"] if r["venue_status"]=="online" and r["scan_state"]=="quote observed"
              and all(isinstance(r.get(k),(float,int)) and math.isfinite(r[k]) and r[k]>0 for k in ("bid","ask","bid_size","ask_size"))
              and r["bid"]<=r["ask"] and not report.get("error")}
        local={key:json.loads(json.dumps(s)) for key,s in self.states.items()}
        closed=[]
        with self.db:
            self.db.execute("insert into survey_cycles values (?,?,?,?,?)",
                (t,len(rows),report.get("observed_pairs",len(rows)),report.get("discovered_pairs",len(rows)),str(report.get("error") or "")))
            self.db.executemany("insert into observations values (?,?,?,?,?,?)",
                [(t,m,r["bid"],r["ask"],r["bid_size"],r["ask_size"]) for m,r in rows.items()])
            history=defaultdict(list)
            cycle_times=[x[0] for x in self.db.execute("select t from survey_cycles where t>=? order by t",(t-HISTORY_SECONDS,))]
            previous_cycle=dict(zip(cycle_times[1:],cycle_times))
            for m,ts,bid,ask,bs,az in self.db.execute("select o.market,o.t,o.bid,o.ask,o.bid_size,o.ask_size from observations o join survey_cycles c on c.t=o.t where o.t>=? order by o.market,o.t",(t-HISTORY_SECONDS,)):
                h=history[m]
                # A single missing market cycle breaks the event history even
                # if the wall-clock interval is below MAX_GAP.
                if h and (ts-h[-1][0]>MAX_GAP or previous_cycle.get(ts)!=h[-1][0]):h.clear()
                h.append((ts,(bid+ask)/2,(bid,ask,bs,az)))
            for (m,h),s in local.items():
                if m not in rows:
                    if s["pending"]:
                        s["pending"]=None;self.reject(s,"market unavailable before entry")
                    s["was_signal"]=False
                    s["unavailable"]+=1
                    s["action"]="market unavailable; position unmarked" if s["position"] else "market unavailable"
            for m,r in rows.items():
                bid,ask=r["bid"],r["ask"];mid=(bid+ask)/2
                cost=flat_cost(bid,ask)
                prices=[v for _,v,_ in history[m]]
                quotes=[v for _,_,v in history[m]]
                for name in NAMES:
                    s=local.setdefault((m,name),new_state())
                    gap=t-s["last_eval"]>MAX_GAP or s["last_eval"]!=self.last
                    s["evaluations"]+=1;s["last_eval"]=t
                    if gap:s["was_signal"]=False
                    level=event(name,prices,cost,quotes)
                    fresh_event=level is not None and not s["was_signal"]
                    s["was_signal"]=level is not None
                    p=s["position"]
                    if p:
                        if p["exit_reason"]:
                            if r["bid_size"]>=p["size"]:
                                exit_price=bid*(1-SLIP)
                                net=exit_price*(1-FEE)/(p["entry"]*(1+FEE))-1
                                fees=FEE*(p["entry"]+exit_price)/(p["entry"]*(1+FEE))
                                closed.append((m,name,p["signal_at"],p["opened"],t,p["entry"],exit_price,net,fees,p["exit_reason"],p.get("version","broad-v5-dev2")))
                                s["position"]=None;s["closed"]+=1;s["action"]="closed shadow experiment"
                            else:s["action"]="exit waiting for displayed bid depth"
                        else:
                            net=bid*(1-SLIP)*(1-FEE)/(p["entry"]*(1+FEE))-1
                            reason=("data gap" if gap else "thesis invalidated" if mid<p["level"] else
                                    "liquidity thesis invalidated" if name==NAMES[2] and r["bid_size"]<r["ask_size"] else
                                    "stop" if mid/p["entry_mid"]-1<=-.01 else
                                    "net target" if net>=.01 else "time cap" if t-p["opened"]>=MAX_HOLD else "")
                            if reason:p["exit_reason"]=reason
                            s["action"]="exit queued" if reason else "monitoring shadow position"
                    elif s["pending"]:
                        p=s["pending"];s["pending"]=None
                        reason=("pending data gap" if gap or t-p["at"]>MAX_GAP else
                                "pending thesis invalidated" if mid<p["level"] else
                                "pending liquidity thesis invalidated" if name==NAMES[2] and (r["bid_size"]/r["ask_size"]<2 or (ask-bid)/mid>.0012) else
                                "pending costs widened" if cost>p["cost"]+.002 else "")
                        if reason:
                            self.reject(s,reason)
                        else:
                            # Tiny notional relative to observed displayed size; normalized returns only.
                            size=min(r["bid_size"],r["ask_size"])*.01
                            s["position"]={"signal_at":p["at"],"opened":t,"entry":ask*(1+SLIP),"entry_mid":mid,
                                           "size":size,"level":p["level"],"exit_reason":"","version":RESEARCH_VERSION}
                            s["action"]="opened unqualified shadow experiment"
                    elif fresh_event:
                        s["signals"]+=1
                        s["pending"]={"at":t,"level":level,"cost":cost}
                        s["action"]="event observed; next-snapshot entry pending"
                    elif len(prices)<6:
                        s["warmup"]+=1;s["action"]="warming contiguous history"
                    else:
                        s["no_signal"]+=1;s["action"]="evaluated; no fresh event"
            self.db.executemany("insert or replace into states values (?,?,?)",[(m,h,json.dumps(s,allow_nan=False)) for (m,h),s in local.items()])
            self.db.executemany("insert into outcomes values (?,?,?,?,?,?,?,?,?,?,?)",closed)
            self.db.execute("insert or replace into metadata values ('last',?)",(t,))
            self.db.execute("delete from observations where t<?",(t-RETENTION_SECONDS,))
            self.db.execute("delete from survey_cycles where t<?",(t-RETENTION_SECONDS,))
        self.states=local;self.last=t
        return self.summary() if summarize else None

    def summary(self):
        by=[]
        for name in NAMES:
            group=[(m,s) for (m,h),s in self.states.items() if h==name]
            fresh=[(m,s) for m,s in group if s["last_eval"]==self.last]
            n,positive,avg=self.db.execute("select count(*),coalesce(sum(net_return>0),0),avg(net_return) from outcomes where hypothesis=? and version=?",(name,RESEARCH_VERSION)).fetchone()
            legacy=self.db.execute("select count(*) from outcomes where hypothesis=? and version!=?",(name,RESEARCH_VERSION)).fetchone()[0]
            by.append({"hypothesis":name,"legacy_closed":legacy,"evaluated_pairs_this_cycle":len(fresh),
                       "total_evaluations":sum(s["evaluations"] for _,s in group),
                       "signals":sum(s["signals"] for _,s in group),"rejected":sum(s["rejects"] for _,s in group),
                       "warmup":sum(s["warmup"] for _,s in group),"no_signal":sum(s["no_signal"] for _,s in group),
                       "unavailable_cycles":sum(s["unavailable"] for _,s in group),
                       "open_shadow_positions":sum(bool(s["position"]) for _,s in group),"closed":n,"positive_closes":positive,
                       "mean_net_return_pct":100*avg if avg is not None else None})
        recent=[dict(zip(("market","hypothesis","signal_at","opened","closed","entry","exit","net_return","fees_return","reason","version"),r))
                for r in self.db.execute("select * from outcomes order by closed desc,market,hypothesis limit 100")]
        return {"observed_at":self.last,"research_version":RESEARCH_VERSION,
                "activity":[{"market":m,"hypothesis":h,"evaluations":s["evaluations"],"last_evaluated_at":s["last_eval"],
                             "signals":s["signals"],"rejected":s["rejects"],"rejection_reasons":s["rejection_reasons"],
                             "warmup":s["warmup"],"no_signal":s["no_signal"],"unavailable_cycles":s["unavailable"],
                             "action":s["action"],"open":bool(s["position"]),"closed":s["closed"]}
                            for (m,h),s in sorted(self.states.items())],
                "scope":"all online observed pairs with positive displayed size",
                "method":"unqualified 30s snapshot-based shadow research; proportional quote-currency returns, no GBP allocation",
                "hypotheses":by,"recent_outcomes":recent,"qualified_candidates":0,
                "observation_retention_hours":24,
                "warnings":["No independent holdout or calibrated forecast. Positive individual shadow outcomes do not establish an edge.",
                            "Market-depth caps are only approximate; venues and pairs are correlated. Not real execution."]}

    def publish(self,result):
        file=self.root/"market-research-report.json";tmp=file.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,allow_nan=False),encoding="utf-8");tmp.replace(file)
