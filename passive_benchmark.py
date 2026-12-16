"""Matched same-entry fixed-horizon benchmark on future observed wide quotes."""
from statistics import mean
from collections import defaultdict
from wide_markets import asset_for

SCHEMA="""create table if not exists passive_benchmarks(
 agent integer, strategy text, market_key text, market text, opened integer,
 due integer, entry real, quantity real, entry_fee real, fee real, slip real,
 closed integer, net real, primary key(agent,opened));"""

def start(agent,strategy,hold):
    return (agent.id,strategy,agent.market_key,agent.market_symbol,agent.opened,
        agent.opened+hold,agent.entry,agent.qty,agent.entry_fee,agent.fee_rate,agent.slip_rate,None,None)

def due_exits(db,rows,t):
    updates=[]
    for agent,opened,key,entry,qty,entry_fee,fee,slip in db.execute(
        "select agent,opened,market_key,entry,quantity,entry_fee,fee,slip from passive_benchmarks where closed is null and due<=?",(t,)):
        r=rows.get(key)
        if r is None or r["observed_at"]!=t or r["quote"].bid_size<qty:continue
        price=r["quote"].bid*(1-slip)
        net=qty*(price-entry)-qty*price*fee-entry_fee
        updates.append((t,net,agent,opened))
    return updates

def summary(db):
    rows=db.execute("""select b.market,b.opened,b.net,f.net,b.entry*b.quantity
      from passive_benchmarks b join probe_fills f on b.agent=f.agent and b.opened=f.opened
      where b.closed is not null""").fetchall()
    clusters=defaultdict(list)
    for market,t,b,f,notional in rows:
        clusters[(asset_for(market),t//300)].append((f/notional,b/notional))
    outcomes=[(mean(x[0] for x in group),mean(x[1] for x in group)) for group in clusters.values()]
    return dict(matched=len(rows),matched_clusters=len(outcomes),pending=db.execute("select count(*) from passive_benchmarks where closed is null").fetchone()[0],
        mean_probe_net_pct=100*mean(f for f,b in outcomes) if outcomes else None,
        mean_passive_net_pct=100*mean(b for f,b in outcomes) if outcomes else None,
        mean_difference_pct=100*mean(f-b for f,b in outcomes) if outcomes else None,
        description="Same-entry fixed-horizon passive comparison; equal-weight asset/5-minute clusters, not independent, random-entry or full-market buy-and-hold.")
