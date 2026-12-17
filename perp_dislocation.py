"""Two forward-only hypotheses. No reconstruction across missed samples."""
from math import isfinite
from statistics import correlation, StatisticsError

REFERENCE = "PF_XBTUSD"
INTERVAL = 300


def initialise(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS observations_v2(
        market TEXT, bucket INTEGER, received REAL, quote_time REAL, mid REAL,
        basis REAL, interest REAL, funding REAL, PRIMARY KEY(market,bucket));
    CREATE INDEX IF NOT EXISTS obs_time ON observations_v2(bucket);
    CREATE TABLE IF NOT EXISTS decisions_v2(
        account TEXT, opened REAL, thesis TEXT, PRIMARY KEY(account,opened));
    CREATE TABLE IF NOT EXISTS scan_v2(id INTEGER PRIMARY KEY, stamp REAL);
    """)


def response(x, y):
    # Relate BTC's five-minute return to the NEXT return, never simultaneous.
    # Exclude a boundary pair between discovery and confirmation.
    if len(x)!=40 or len(y)!=40:
        return None
    lead = [b/a-1 for a,b in zip(x,x[1:])]
    lag = [b/a-1 for a,b in zip(y,y[1:])]
    try:
        train = correlation(lead[:25],lag[1:26])
        check = correlation(lead[26:38],lag[27:39])
    except StatisticsError:
        return None
    if train>.45 and check>.35 and abs(lead[-1])>.005 and abs(lag[-1])<abs(lead[-1])/2:
        return (1 if lead[-1]>0 else -1), dict(
            leader=REFERENCE, train_correlation=train, confirmation_correlation=check,
            leader_return=lead[-1], follower_return=lag[-1], interval_seconds=INTERVAL)


def observe(db, now, book):
    bucket = int(now)//INTERVAL
    # Use a narrow common time slice, never compare asynchronous late arrivals.
    if now%INTERVAL > 15:
        return {}, {}
    rows=[]
    for m,q in book.items():
        if not q.valid(now) or abs(now-q.time)>10:
            continue
        mid=(q.bid+q.ask)/2
        index=getattr(q,"index_price",None)
        oi=getattr(q,"open_interest",None)
        basis=mid/index-1 if index and isfinite(index) and index>0 else None
        rows.append((m,bucket,now,q.time,mid,basis,oi if oi and isfinite(oi) and oi>0 else None,q.rate))
    db.executemany("INSERT OR IGNORE INTO observations_v2 VALUES(?,?,?,?,?,?,?,?)",rows)
    db.execute("DELETE FROM observations_v2 WHERE bucket<?",(bucket-39,))
    series={}
    for r in db.execute("SELECT * FROM observations_v2 WHERE bucket BETWEEN ? AND ? ORDER BY market,bucket",(bucket-39,bucket)):
        series.setdefault(r["market"],[]).append(r)
    signals, facts={},{}
    btc=series.get(REFERENCE,[])
    for m,h in series.items():
        last=h[-1]
        if last["received"]!=now:
            continue
        if len(h)>=2 and h[-2]["bucket"]==bucket-1:
            old=h[-2]
            if all(r["basis"] is not None and r["interest"] for r in (old,last)):
                b=last["basis"]
                # Crowded premium/discount shrinking as open contracts disappear.
                if (abs(old["basis"])>.006 and b*old["basis"]>0
                        and abs(b)<abs(old["basis"])*.8 and b*last["funding"]>0
                        and last["interest"]<old["interest"]*.98):
                    signals.setdefault(m,{})["basis-unwind"]=-1 if b>0 else 1
                    facts[m,"basis-unwind"]=dict(previous_basis=old["basis"],basis=b,
                        interest_change=last["interest"]/old["interest"]-1,interval_seconds=INTERVAL)
        if m!=REFERENCE and len(h)==len(btc)==40 and all(
                abs(a["quote_time"]-b["quote_time"])<=10 for a,b in zip(h,btc)):
            result=response([r["mid"] for r in btc],[r["mid"] for r in h])
            if result:
                signals.setdefault(m,{})["leader-response"]=result[0]
                facts[m,"leader-response"]=result[1]
    return signals,facts
