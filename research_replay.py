"""Read-only chronological replay of a V5 survey ledger.

Explicit half-open UTC train/holdout windows, separate fresh engines, no
parameter selection, no cross-boundary positions. This is research
diagnostics, not cost qualification or forward profitability evidence.
"""
import argparse
import hashlib
import json
import math
import sqlite3
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from broad_research import BroadResearch, FEE, SLIP, MAX_GAP, NAMES, RESEARCH_VERSION

MAX_WINDOW=24*3600
MAX_CYCLES=3500
MAX_ROWS=3_500_000
CLUSTER_SECONDS=600


def timestamp(value):
    d=datetime.fromisoformat(value.replace("Z","+00:00"))
    if d.tzinfo is None or d.utcoffset().total_seconds()!=0 or d.microsecond:
        raise ValueError("Use whole-second UTC timestamps with Z or +00:00")
    return int(d.timestamp())


def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()


def metrics(engine):
    results=[]
    for name in NAMES:
        states=[s for (m,h),s in engine.states.items() if h==name]
        rows=engine.db.execute("select signal_at,net_return,fees_return from outcomes where hypothesis=? order by signal_at,market",(name,)).fetchall()
        clusters=defaultdict(list)
        for t,net,fees in rows:
            clusters[t//CLUSTER_SECONDS].append(net)
        returns=[sum(v)/len(v) for v in clusters.values()]
        n=len(rows)
        results.append({"hypothesis":name,
            "evaluations":sum(s["evaluations"] for s in states),
            "pairs_evaluated":len(states),"signals":sum(s["signals"] for s in states),
            "entry_rejections":sum(s["rejects"] for s in states),
            "closed":n,"positive_closes":sum(net>0 for _,net,_ in rows),
            "mean_net_return_pct":100*sum(net for _,net,_ in rows)/n if n else None,
            "mean_pre_fee_execution_return_pct":100*sum(net+fees for _,net,fees in rows)/n if n else None,
            "mean_fee_return_pct":100*sum(fees for _,_,fees in rows)/n if n else None,
            "time_clusters":len(returns),"cluster_mean_net_return_pct":100*sum(returns)/len(returns) if returns else None,
            "open_at_boundary":sum(bool(s["position"]) for s in states),
            "pending_at_boundary":sum(bool(s["pending"]) for s in states)})
    return results


def replay_partition(db,start,end,cycles,root,digest):
    engine=BroadResearch(root)
    prior=None;max_gap=0;gaps=0;failures=0;empty=0;rows_count=0
    pair_ids=set()
    try:
        for t,count,observed,discovered,error in cycles:
            if prior is not None:
                gap=t-prior
                max_gap=max(max_gap,gap)
                gaps+=gap>MAX_GAP
            prior=t
            rows=db.execute("select market,bid,ask,bid_size,ask_size from observations where t=? order by market",(t,)).fetchall()
            if len(rows)!=count or (error and rows) or any(not all(math.isfinite(v) and v>0 for v in r[1:]) or r[1]>r[2] for r in rows):
                raise ValueError(f"Missing or inconsistent quote inputs at cycle {t}")
            rows_count+=len(rows);failures+=bool(error);empty+=not rows
            pair_ids.update(r[0] for r in rows)
            digest.update(json.dumps([t,count,observed,discovered,error,rows],separators=(",",":"),allow_nan=False).encode())
            engine.process({"observed_at":t,"error":error,"observed_pairs":observed,
                "discovered_pairs":discovered,"pairs":[{"id":m,"venue_status":"online",
                "scan_state":"quote observed","bid":bid,"ask":ask,"bid_size":bs,"ask_size":a}
                for m,bid,ask,bs,a in rows]},summarize=False)
        start_gap=cycles[0][0]-start if cycles else None
        end_gap=end-cycles[-1][0] if cycles else None
        return {"start_inclusive":iso(start),"end_exclusive":iso(end),
            "cycles":len(cycles),"input_rows":rows_count,"distinct_eligible_pairs":len(pair_ids),
            "feed_error_cycles":failures,"zero_eligible_cycles":empty,"long_internal_gaps":gaps,
            "max_internal_gap_seconds":max_gap,"start_gap_seconds":start_gap,"end_gap_seconds":end_gap,
            "boundary_coverage_ok":bool(cycles and start_gap<=MAX_GAP and end_gap<=MAX_GAP),
            "hypotheses":metrics(engine)}
    finally:
        engine.db.close()


def replay(source,start,split,end):
    if not start<split<end or end-start>MAX_WINDOW:
        raise ValueError("Require start < split < end and a maximum 24-hour window")
    source=Path(source).resolve(strict=True)
    # URI read-only; no backup mutation or access to any V4 ledger.
    if source.name!="market-research-v5.sqlite":
        raise ValueError("Expected a market-research-v5.sqlite input, not a funded or V4 ledger")
    db=sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)
    try:
        db.execute("pragma query_only=ON")
        db.execute("BEGIN")
        try:
            cycles=db.execute("select t,eligible_pairs,observed_pairs,discovered_pairs,source_error from survey_cycles where t>=? and t<? order by t",(start,end)).fetchall()
        except sqlite3.OperationalError as exc:
            raise ValueError("No dev3 survey-cycle journal; dev2 quote-only data cannot establish outage coverage") from exc
        if not cycles:
            raise ValueError("No journaled cycles in the requested interval")
        count=sum(c[1] for c in cycles)
        if len(cycles)>MAX_CYCLES or count>MAX_ROWS:
            raise ValueError("Replay exceeds bounded input budget; shorten windows")
        # Old, unjournaled inputs cannot silently fill missing cycles.
        orphan=db.execute("select count(*) from observations o left join survey_cycles c on c.t=o.t where o.t>=? and o.t<? and c.t is null",(start,end)).fetchone()[0]
        if orphan:
            raise ValueError("Interval includes unjournaled quote inputs; choose a dev3-only interval")
        if any(c[1]<0 or c[2]<c[1] or c[3]<c[2] for c in cycles):
            raise ValueError("Inconsistent coverage metadata")
        pre=[c for c in cycles if c[0]<split];post=[c for c in cycles if c[0]>=split]
        if not pre or not post:
            raise ValueError("Both train and holdout require journaled cycles")
        digest=hashlib.sha256()
        with tempfile.TemporaryDirectory(prefix="swarm-v5-replay-") as directory:
            a=Path(directory)/"train";b=Path(directory)/"holdout";a.mkdir();b.mkdir()
            train=replay_partition(db,start,split,pre,a,digest)
            holdout=replay_partition(db,split,end,post,b,digest)
        return {"research_version":RESEARCH_VERSION,"source_kind":"recorded-input provenance unverified",
            "input_sha256":digest.hexdigest(),"execution":{"fee_each_side":FEE,"slippage_each_side":SLIP},
            "time_cluster_seconds":CLUSTER_SECONDS,"train":train,"holdout":holdout,
            "baseline":"no trade: 0% return; no pooled cash allocation",
            "qualified_candidates":0,
            "warnings":["Both partitions start flat with independent warmup; no boundary fills fabricated.",
              "Time clusters reduce duplicate counting but are not statistically independent.",
              "All predeclared hypotheses reported; no parameter selection, no promotion, no confidence claim.",
              "Closed-only outcomes can be biased by unresolved positions and feed coverage.",
              "Replay is not forward paper evidence; source authenticity and exchange-time freshness unverified."]}
    finally:
        db.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    for key in ("start","split","end"):
        p.add_argument("--"+key,required=True,type=timestamp)
    p.add_argument("--output",type=Path,help="Optional new JSON file; an existing path is never overwritten")
    a=p.parse_args()
    result=replay(a.source,a.start,a.split,a.end)
    body=json.dumps(result,indent=2,allow_nan=False)
    if a.output:
        with a.output.open("x",encoding="utf-8") as f:f.write(body+"\n")
    else:print(body)

if __name__=="__main__":
    main()
