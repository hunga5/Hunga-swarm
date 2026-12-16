"""Chronological, cost-adjusted paper hypothesis tournament. No real execution."""
import json
from dataclasses import asdict

WINDOW = 3*3600
MIN_TRADES = 20
MIN_HOURS = 2
MIN_QUOTES_PER_HOUR = 60
MAX_PROMOTIONS = 8

SCHEMA = """
create table if not exists evolution_probes(strategy text primary key,payload text not null,active integer not null);
create table if not exists probe_fills(agent integer,strategy text,market text,signal_at integer,opened integer,closed integer,entry real,exit real,quantity real,net real,fees real,reason text,primary key(agent,opened));
create index if not exists probe_fills_closed on probe_fills(closed,strategy);
create table if not exists evolution_rounds(window integer primary key,payload text not null);
create table if not exists evolution_promotions(slot integer,at integer,old_strategy text,new_strategy text,payload text not null,primary key(slot,at));
"""

def stats(db, table, start, end):
    # Both entry and exit must lie within the window; no carry-over leakage.
    assert table in ("fills","probe_fills")
    return {(i,s):{"trades":n,"net":p,"hours":h} for i,s,n,p,h in db.execute(
        f"select agent,strategy,count(*),sum(net),count(distinct closed/3600) from {table} where opened>=? and closed<? and closed>=? group by agent,strategy",
        (start,end,start))}

def covered(db,start,end):
    return db.execute("select count(*) from (select t/3600 from history where t>=? and t<? group by t/3600 having count(*)>=?)",(start,end,MIN_QUOTES_PER_HOUR)).fetchone()[0]

def eligible(s,positive):
    return bool(s and s["trades"]>=MIN_TRADES and s["hours"]>=MIN_HOURS and (s["net"]>0 if positive else s["net"]<0))

def advance(db,t,agents,probes,pool,registry,agent_factory):
    """Run inside the caller's ledger transaction. Inputs are staged copies.
    Promotions retain all funded account history; probe gains never transfer.
    The previous window selects a pair, then the next complete window must
    independently confirm both sides. A candidate cannot inherit validation.
    """
    window=t//WINDOW*WINDOW
    existing=db.execute("select payload from evolution_rounds where window=?",(window,)).fetchone()
    if existing:return json.loads(existing[0]),probes
    start=window-WINDOW
    coverage=covered(db,start,window)
    fs=stats(db,"fills",start,window)
    ps=stats(db,"probe_fills",start,window)
    prior=db.execute("select payload from evolution_rounds where window=?",(start,)).fetchone()
    prior_round=json.loads(prior[0]) if prior else {}
    old_pairs=prior_round.get("nominations",[])
    # A late review must never credit trades observed before the nomination.
    holdout_start=max(start,prior_round.get("reviewed_at",start))
    hf=stats(db,"fills",holdout_start,window) if old_pairs else {}
    hp=stats(db,"probe_fills",holdout_start,window) if old_pairs else {}
    holdout_coverage=covered(db,holdout_start,window) if old_pairs else 0
    by_slot={a.id:a for a in agents}
    by_probe={a.family:a for a in probes}
    replacements=[];dismissed=[]
    seen={x[0] for x in db.execute("select strategy from evolution_probes")}
    # Promote only flat incumbents and probes. The fixed pair and the holdout
    # interval are recorded; no retrospective selection from the holdout.
    for pair in old_pairs:
        a=by_slot.get(pair["slot"]);p=by_probe.get(pair["candidate"])
        incumbent=hf.get((pair["slot"],pair["incumbent"]))
        candidate=hp.get((p.id,p.family)) if p else None
        if (holdout_coverage<MIN_HOURS or not a or not p or a.family!=pair["incumbent"] or
            a.qty or p.qty or a.exit_pending_at or p.exit_pending_at or
            not eligible(incumbent,False) or not eligible(candidate,True)):
            dismissed.append({"slot":pair["slot"],"candidate":pair["candidate"],"reason":"holdout evidence/flat-position gate not met"})
            continue
        next_strategy=next((s for s in pool if s.id not in seen),None)
        if next_strategy is None: # preserve the size of the probe cohort
            dismissed.append({"slot":a.id,"candidate":p.family,"reason":"unseen candidate pool exhausted"})
            continue
        payload={"training":pair,"holdout_incumbent":incumbent,"holdout_candidate":candidate,
                 "holdout_start":holdout_start,"holdout_end":window,"coverage_hours":holdout_coverage,
                 "old_account":asdict(a),"probe_account":asdict(p)}
        old=a.family
        a.family=p.family;a.pending_at=0;a.pending_mid=0.;a.signal_at=0
        a.last_action="new generation awaiting evaluation";a.last_evaluated_at=0;a.last_rejection=""
        a.generation+=1;a.generation_trades_start=a.trades;a.generation_realized_start=a.realized
        a.generation_entries_start=a.entries
        a.entry=0.;a.entry_mid=0.;a.entry_fee=0.;a.opened=0
        db.execute("insert into evolution_promotions values (?,?,?,?,?)",(a.id,t,old,a.family,json.dumps(payload,allow_nan=False)))
        db.execute("update evolution_probes set payload=?,active=0 where strategy=?",(json.dumps(asdict(p)),p.family))
        probes.remove(p);by_probe.pop(p.family)
        new=agent_factory(next_strategy)
        probes.append(new);by_probe[new.family]=new;seen.add(new.family)
        replacements.append({"slot":a.id,"old":old,"new":a.family,"training_net":pair["candidate_stats"]["net"],"holdout_net":candidate["net"]})
    # Nominate best eligible challenger versus worst eligible conditional
    # incumbent in the same mechanism, max one pairing per parent per window.
    nominations=[];used=set()
    if coverage>=MIN_HOURS:
        winners=sorted((p for p in probes if eligible(ps.get((p.id,p.family)),True)),
                       key=lambda p:(ps[(p.id,p.family)]["net"]/ps[(p.id,p.family)]["trades"],p.family),reverse=True)
        for p in winners:
            parent=registry[p.family].base_id
            if parent in used:continue
            losers=[a for a in agents if registry[a.family].kind=="conditional" and registry[a.family].base_id==parent
                    and eligible(fs.get((a.id,a.family)),False)]
            if not losers:continue
            a=min(losers,key=lambda a:(fs[(a.id,a.family)]["net"]/fs[(a.id,a.family)]["trades"],a.id))
            nominations.append({"slot":a.id,"incumbent":a.family,"candidate":p.family,"train_start":start,"train_end":window,
                                "incumbent_stats":fs[(a.id,a.family)],"candidate_stats":ps[(p.id,p.family)]})
            used.add(parent)
            if len(nominations)>=MAX_PROMOTIONS:break
    result={"window":window,"reviewed_at":t,"next_review":window+WINDOW,"training_coverage_hours":coverage,"minimum_trades":MIN_TRADES,
            "minimum_hours":MIN_HOURS,"window_hours":WINDOW//3600,"minimum_quotes_per_hour":MIN_QUOTES_PER_HOUR,
            "nominations":nominations,"promotions":replacements,"dismissed":dismissed}
    db.execute("insert into evolution_rounds values (?,?)",(window,json.dumps(result,allow_nan=False)))
    return result,probes
