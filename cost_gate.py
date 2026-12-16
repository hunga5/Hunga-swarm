"""Cost-budget and chronological empirical mid-return screening for simulation."""
from collections import defaultdict
from math import isfinite, sqrt
from statistics import mean, stdev

# Explicit research settings, not optimized against the uploaded outcomes.
COLD_COST_MAX=.012
MARGIN=.0015
MIN_CLUSTERS=20
MIN_SPAN=7200
LOOKBACK=86400
SCHEMA="""create table if not exists cost_observations(
 cohort text, agent integer, opened integer, closed integer, signal_at integer,
 parent text, asset text, cadence text, fee real, gross_mid_return real,
 primary key(cohort,agent,opened));
 create index if not exists cost_closed on cost_observations(closed);"""

def required_move(q,fee,slip):
    """Mid-price gain necessary to break even if proportional spread is unchanged.
    Fee/slip are already effective per-side rates (FX leg included if relevant)."""
    return q.ask*(1+slip)*(1+fee)/(q.bid*(1-slip)*(1-fee))-1

def estimates(db,t):
    """Previous completed fills only, one mean per parent/asset/30s signal bucket.
    The heuristic penalty is not a statistical confidence bound."""
    raw=db.execute("""select parent,asset,cadence,fee,signal_at,closed,gross_mid_return
        from cost_observations where signal_at>=? and closed<?""",(t-LOOKBACK,t)).fetchall()
    buckets=defaultdict(list); span=defaultdict(list)
    for parent,asset,cadence,fee,signal,closed,ret in raw:
        if not isfinite(ret):continue
        key=(parent,cadence,fee)
        buckets[key+(asset,signal//30)].append(ret)
        span[key].append(signal)
    cohorts=defaultdict(list)
    for key,v in buckets.items():cohorts[key[:3]].append(mean(v))
    out={}
    for key,values in cohorts.items():
        n=len(values)
        if n>=MIN_CLUSTERS and max(span[key])-min(span[key])>=MIN_SPAN:
            out[key]={"clusters":n,"gross_mean":mean(values),
                      "estimate":mean(values)-stdev(values)/sqrt(n)}
    return out

def decide(q,fee,slip,forecast=None,probe=False):
    cost=required_move(q,fee,slip)
    if probe:return True,"probe: observing",cost
    if forecast is None:
        return cost<=COLD_COST_MAX,"uncalibrated exploration" if cost<=COLD_COST_MAX else "cold-start cost budget",cost
    allowed=forecast["estimate"]>cost+MARGIN
    return allowed,"historical edge above cost" if allowed else "estimated gross edge below cost + margin",cost
