"""Market-wide, unitless shadow research; strictly paper-only.

Evaluates two predeclared hypotheses per observed eligible market. Results are
normalized returns in each pair's quote currency, NOT GBP portfolio P&L or
independent evidence. No orders or funding. A price-amplitude screen is not
a forecast or evidence of an edge.
"""
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

FEE=.004
SLIP=.0003
MAX_GAP=90
MAX_HOLD=600
HISTORY_SECONDS=360
RETENTION_SECONDS=86400
NAMES=("momentum-continuation","selloff-rebound")


def flat_cost(bid,ask):
    return 1-bid*(1-SLIP)*(1-FEE)/(ask*(1+SLIP)*(1+FEE))


def event(name,prices,cost):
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
    return None


def new_state():
    return {"evaluations":0,"signals":0,"rejects":0,"last_eval":0,"action":"waiting",
            "was_signal":False,"pending":None,"position":None,"closed":0}


class BroadResearch:
    def __init__(self,root):
        self.root=Path(root)
        self.db=sqlite3.connect(self.root/"market-research-v5.sqlite")
        self.db.executescript("""
          create table if not exists observations(t integer,market text,bid real,ask real,
            bid_size real,ask_size real,primary key(market,t));
          create index if not exists obs_t on observations(t);
          create table if not exists states(market text,hypothesis text,payload text,primary key(market,hypothesis));
          create table if not exists outcomes(market text,hypothesis text,signal_at integer,opened integer,
            closed integer,entry real,exit real,net_return real,fees_return real,reason text,
            primary key(market,hypothesis,opened));
          create table if not exists metadata(key text primary key,value integer);
        """)
        self.last=self.db.execute("select coalesce((select value from metadata where key='last'),0)").fetchone()[0]
        self.states={(m,h):json.loads(p) for m,h,p in self.db.execute("select market,hypothesis,payload from states")}

    def process(self,report):
        t=report["observed_at"]
        if t<=self.last:
            return self.summary()
        rows={r["id"]:r for r in report["pairs"] if r["venue_status"]=="online" and r["scan_state"]=="quote observed"
              and all(isinstance(r.get(k),(float,int)) and r[k]>0 for k in ("bid","ask","bid_size","ask_size"))
              and r["bid"]<=r["ask"]}
        local={key:json.loads(json.dumps(s)) for key,s in self.states.items()}
        closed=[]
        rejected=0
        with self.db:
            self.db.executemany("insert into observations values (?,?,?,?,?,?)",
                [(t,m,r["bid"],r["ask"],r["bid_size"],r["ask_size"]) for m,r in rows.items()])
            history=defaultdict(list)
            for m,ts,bid,ask in self.db.execute("select market,t,bid,ask from observations where t>=? order by market,t",(t-HISTORY_SECONDS,)):
                h=history[m]
                if h and ts-h[-1][0]>MAX_GAP:h.clear()
                h.append((ts,(bid+ask)/2))
            for (m,h),s in local.items():
                if m not in rows:
                    if s["pending"]:
                        s["pending"]=None;s["rejects"]+=1;rejected+=1
                    s["was_signal"]=False
                    s["action"]="market unavailable; position unmarked" if s["position"] else "market unavailable"
            for m,r in rows.items():
                bid,ask=r["bid"],r["ask"];mid=(bid+ask)/2
                cost=flat_cost(bid,ask)
                prices=[v for _,v in history[m]]
                for name in NAMES:
                    s=local.setdefault((m,name),new_state())
                    gap=t-s["last_eval"]>MAX_GAP
                    s["evaluations"]+=1;s["last_eval"]=t
                    if gap:s["was_signal"]=False
                    level=event(name,prices,cost)
                    fresh_event=level is not None and not s["was_signal"]
                    s["was_signal"]=level is not None
                    p=s["position"]
                    if p:
                        if p["exit_reason"]:
                            if r["bid_size"]>=p["size"]:
                                exit_price=bid*(1-SLIP)
                                net=exit_price*(1-FEE)/(p["entry"]*(1+FEE))-1
                                fees=FEE*(p["entry"]+exit_price)/(p["entry"]*(1+FEE))
                                closed.append((m,name,p["signal_at"],p["opened"],t,p["entry"],exit_price,net,fees,p["exit_reason"]))
                                s["position"]=None;s["closed"]+=1;s["action"]="closed shadow experiment"
                            else:s["action"]="exit waiting for displayed bid depth"
                        else:
                            net=bid*(1-SLIP)*(1-FEE)/(p["entry"]*(1+FEE))-1
                            reason=("data gap" if gap else "thesis invalidated" if mid<p["level"] else
                                    "stop" if mid/p["entry_mid"]-1<=-.01 else
                                    "net target" if net>=.01 else "time cap" if t-p["opened"]>=MAX_HOLD else "")
                            if reason:p["exit_reason"]=reason
                            s["action"]="exit queued" if reason else "monitoring shadow position"
                    elif s["pending"]:
                        p=s["pending"];s["pending"]=None
                        if gap or t-p["at"]>MAX_GAP or mid<p["level"] or cost>p["cost"]+.002 or r["ask_size"]<=0:
                            s["rejects"]+=1;rejected+=1;s["action"]="pending thesis/cost/data rejected"
                        else:
                            # Tiny notional relative to observed displayed size; normalized returns only.
                            size=min(r["bid_size"],r["ask_size"])*.01
                            s["position"]={"signal_at":p["at"],"opened":t,"entry":ask*(1+SLIP),"entry_mid":mid,
                                           "size":size,"level":p["level"],"exit_reason":""}
                            s["action"]="opened unqualified shadow experiment"
                    elif fresh_event:
                        s["signals"]+=1
                        s["pending"]={"at":t,"level":level,"cost":cost}
                        s["action"]="event observed; next-snapshot entry pending"
                    else:s["action"]="evaluated; no fresh event"
            self.db.executemany("insert or replace into states values (?,?,?)",[(m,h,json.dumps(s,allow_nan=False)) for (m,h),s in local.items()])
            self.db.executemany("insert into outcomes values (?,?,?,?,?,?,?,?,?,?)",closed)
            self.db.execute("insert or replace into metadata values ('last',?)",(t,))
            self.db.execute("delete from observations where t<?",(t-RETENTION_SECONDS,))
        self.states=local;self.last=t
        return self.summary()

    def summary(self):
        by=[]
        for name in NAMES:
            group=[(m,s) for (m,h),s in self.states.items() if h==name]
            fresh=[(m,s) for m,s in group if s["last_eval"]==self.last]
            n,positive,avg=self.db.execute("select count(*),coalesce(sum(net_return>0),0),avg(net_return) from outcomes where hypothesis=?",(name,)).fetchone()
            by.append({"hypothesis":name,"evaluated_pairs_this_cycle":len(fresh),
                       "total_evaluations":sum(s["evaluations"] for _,s in group),
                       "signals":sum(s["signals"] for _,s in group),"rejected":sum(s["rejects"] for _,s in group),
                       "open_shadow_positions":sum(bool(s["position"]) for _,s in group),"closed":n,"positive_closes":positive,
                       "mean_net_return_pct":100*avg if avg is not None else None})
        recent=[dict(zip(("market","hypothesis","signal_at","opened","closed","entry","exit","net_return","fees_return","reason"),r))
                for r in self.db.execute("select * from outcomes order by closed desc,market,hypothesis limit 100")]
        return {"observed_at":self.last,"scope":"all online observed pairs with positive displayed size",
                "method":"unqualified 30s snapshot-based shadow research; proportional quote-currency returns, no GBP allocation",
                "hypotheses":by,"recent_outcomes":recent,"qualified_candidates":0,
                "observation_retention_hours":24,
                "warnings":["No independent holdout or calibrated forecast. Positive individual shadow outcomes do not establish an edge.",
                            "Market-depth caps are only approximate; venues and pairs are correlated. Not real execution."]}

    def publish(self,result):
        file=self.root/"market-research-report.json";tmp=file.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,allow_nan=False),encoding="utf-8");tmp.replace(file)
