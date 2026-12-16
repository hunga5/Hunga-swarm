"""Probe-only, walk-forward validation of a descriptive gross-return estimator.

Predictions are frozen at the actual review time. A completed window is never
backfilled when the process was offline. No balances or real orders here.
"""
import json
from collections import defaultdict
from statistics import mean, stdev
from math import sqrt
from cost_gate import MARGIN, required_move
from wide_markets import portable, parent

WINDOW=3*3600
LOOKBACK=7*86400
BUCKET=300
MIN_TRAIN=30
MIN_TRAIN_SPAN=6*3600
MIN_TEST=15
MIN_SELECTED=10
MIN_TEST_SPAN=3600
REQUIRED_PASSES=2
SCHEMA="""create table if not exists probe_learning_samples(
 agent integer, opened integer, closed integer, signal_at integer,
 parent text, asset text, cadence text, fee real, gross real, net real,
 signal_cost real, primary key(agent,opened));
 create index if not exists probe_learning_closed on probe_learning_samples(closed);
 create table if not exists probe_learning_rounds(
 window integer primary key, frozen_at integer, payload text not null);
 create table if not exists probe_learning_reviews(
 window integer primary key, payload text not null);"""

def balanced_probes(pool,count):
    """Predeclared round robin across eligible parent/cadence categories."""
    groups=defaultdict(list)
    for s in pool:groups[(parent(s),"wide" if portable(s) else "fast")].append(s)
    result=[]
    while len(result)<count:
        before=len(result)
        for k in sorted(groups):
            if groups[k]:result.append(groups[k].pop(0))
            if len(result)==count:return result
        if len(result)==before:break
    if len(result)!=count:raise ValueError("Insufficient probe candidates")
    return result

def clustered(db,start,end):
    # Do not credit positions signalled before a training/test interval or
    # closed at/after its exclusive end.
    rows=db.execute("""select parent,asset,cadence,fee,signal_at,gross,net,signal_cost
       from probe_learning_samples where signal_at>=? and opened>=? and closed<?
       and signal_at<=opened and opened<closed""",(start,start,end)).fetchall()
    groups=defaultdict(list)
    for p,a,c,f,t,g,n,k in rows:
        groups[(p,c,f,a,t//BUCKET)].append((t,g,n,k))
    out=defaultdict(list)
    for key,vals in groups.items():
        out[key[:3]].append(dict(t=min(x[0] for x in vals),
              gross=mean(x[1] for x in vals),net=mean(x[2] for x in vals),
              cost=mean(x[3] for x in vals)))
    return out

def encode(key):
    return json.dumps(key,separators=(",",":"))

def train(db,t):
    result={}
    for k,rows in clustered(db,t-LOOKBACK,t).items():
        returns=[x["gross"] for x in rows];n=len(rows)
        if n>=MIN_TRAIN and max(x["t"] for x in rows)-min(x["t"] for x in rows)>=MIN_TRAIN_SPAN:
            result[encode(k)]=dict(clusters=n,estimate=mean(returns)-stdev(returns)/sqrt(n),gross_mean=mean(returns))
    return result

def review(db,window,frozen_at,forecasts):
    out={}
    test=clustered(db,frozen_at,window+WINDOW)
    for k,f in forecasts.items():
        values=test.get(tuple(json.loads(k)),[])
        selected=[x for x in values if f["estimate"]>x["cost"]+MARGIN]
        n=len(values)
        error=mean(abs(x["gross"]-f["estimate"]) for x in values) if n else None
        zero=mean(abs(x["gross"]) for x in values) if n else None
        net=mean(x["net"] for x in selected) if selected else None
        span=max((x["t"] for x in values),default=0)-min((x["t"] for x in values),default=0)
        selected_span=max((x["t"] for x in selected),default=0)-min((x["t"] for x in selected),default=0)
        passed=bool(n>=MIN_TEST and len(selected)>=MIN_SELECTED and span>=MIN_TEST_SPAN
            and selected_span>=MIN_TEST_SPAN and error<zero and net>0)
        out[k]=dict(clusters=n,selected=len(selected),mean_selected_net=net,
            mean_absolute_error=error,zero_forecast_error=zero,passed=passed,
            positive_selected=sum(x["net"]>0 for x in selected))
    return out

def advance(db,t):
    window=t//WINDOW*WINDOW
    saved=db.execute("select frozen_at,payload from probe_learning_rounds where window=?",(window,)).fetchone()
    if saved:
        return json.loads(saved[1])
    # Review only the immediately previous, actually frozen window. Do not
    # fabricate forecasts/reviews for intervals while offline.
    prior=db.execute("select frozen_at,payload from probe_learning_rounds where window=?",(window-WINDOW,)).fetchone()
    with db:
        if prior:
            scores=review(db,window-WINDOW,prior[0],json.loads(prior[1])["forecasts"])
            db.execute("insert or ignore into probe_learning_reviews values (?,?)",(window-WINDOW,json.dumps(scores,allow_nan=False)))
        forecasts=train(db,t)
        consecutive=[]
        for i in range(1,REQUIRED_PASSES+1):
            row=db.execute("select payload from probe_learning_reviews where window=?",(window-i*WINDOW,)).fetchone()
            consecutive.append(json.loads(row[0]) if row else {})
        qualified=[k for k in forecasts if all(r.get(k,{}).get("passed") for r in consecutive)]
        payload=dict(window=window,frozen_at=t,next_review=window+WINDOW,forecasts=forecasts,
             qualified=qualified,previous_review=consecutive[0],required_passes=REQUIRED_PASSES,
             training_lookback_days=7,minimum_train_clusters=MIN_TRAIN,minimum_test_clusters=MIN_TEST,
             minimum_selected_clusters=MIN_SELECTED,cluster_seconds=BUCKET,
             baseline="zero gross forecast MAE; cash net return 0; random and passive not implemented",
             qualification="group-level research evidence only; not independent or strategy-level proof")
        db.execute("insert into probe_learning_rounds values (?,?,?)",(window,t,json.dumps(payload,allow_nan=False)))
    return payload

def validated_decide(q,fee,slip,group,result,probe=False,as_of=None):
    cost=required_move(q,fee,slip)
    if probe:return True,"probe: observing",cost,None
    key=encode(group);forecast=result.get("forecasts",{}).get(key)
    if key not in result.get("qualified",[]) or forecast is None or (as_of is not None and not result.get("frozen_at",0)<=as_of<result.get("next_review",0)):
        return False,"awaiting sequential probe validation",cost,None
    edge=forecast["estimate"]
    allowed=edge>cost+MARGIN
    return allowed,"validated group estimate above cost" if allowed else "estimated edge below cost + margin",cost,edge
