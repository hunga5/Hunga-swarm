"""Cloud adaptation of SWARM agent accounting. Public Kraken quotes only."""
import json, math, random, sqlite3, time, urllib.request
from pathlib import Path
from datetime import datetime, timezone
from collections import deque
from dataclasses import dataclass, asdict
FEE=.004
SLIP=.0003
@dataclass
class Agent:
    id:int
    family:str
    threshold:float
    hold:int
    market:str
    cash:float=500.
    qty:float=0.
    entry:float=0.
    opened:int=0
    trades:int=0
    fees:float=0.
    peak:float=500.
    drawdown:float=0.
    def equity(self,b,a):
        return self.cash+self.qty*(b if self.qty>=0 else a)
    def step(self,t,b,a,s):
        fill=None
        if self.qty and t-self.opened>=self.hold:
            q=self.qty;p=b*(1-SLIP) if q>0 else a*(1+SLIP)
            fee=abs(q*p)*FEE
            entryfee=abs(q*self.entry)*FEE
            self.cash+=q*p-fee;self.fees+=fee;self.qty=0.;self.trades+=1
            fill=(self.id,self.opened,t,1 if q>0 else -1,self.entry,p,abs(q),q*(p-self.entry)-fee-entryfee,fee+entryfee)
        elif not self.qty and abs(s)>=self.threshold and self.cash>10:
            p=a*(1+SLIP) if s>0 else b*(1-SLIP)
            self.qty=(1 if s>0 else -1)*min(50.,self.cash*.1)/p
            fee=abs(self.qty*p)*FEE
            self.cash-=self.qty*p+fee;self.fees+=fee;self.entry=p;self.opened=t
        eq=self.equity(b,a);self.peak=max(self.peak,eq);self.drawdown=max(self.drawdown,1-eq/self.peak)
        return fill
def run(root):
    db=sqlite3.connect(root/'cloud.sqlite')
    db.executescript('create table if not exists agents(id integer primary key,payload text);create table if not exists fills(agent integer,opened integer,closed integer,side integer,entry real,exit real,quantity real,net real,fees real,primary key(agent,opened));create table if not exists history(t integer primary key,equity real);')
    rng=random.Random(2026)
    agents=[Agent(**json.loads(p)) for p, in db.execute('select payload from agents order by id')]
    if not agents: agents=[Agent(i,['momentum','reversal','trend','trend_reversal'][i%4],rng.uniform(.00005,.0015),rng.randint(5,120),['BTC/GBP','ETH/GBP'][(i//4)%2]) for i in range(1000)]
    hist={m:deque(maxlen=60) for m in ('BTC/GBP','ETH/GBP')}
    last=0;events=0
    while True:
        try:
            with urllib.request.urlopen('https://api.kraken.com/0/public/Ticker?pair=XBTGBP,ETHGBP',timeout=10) as f: raw=json.load(f)
            if raw['error']: raise ValueError('Kraken error')
            quotes={}
            for k,v in raw['result'].items():
                m='BTC/GBP' if 'XBT' in k or 'BTC' in k else 'ETH/GBP' if 'ETH' in k else None
                b,a=float(v['b'][0]),float(v['a'][0])
                if m and math.isfinite(b) and math.isfinite(a) and 0<b<=a:quotes[m]=(b,a)
            if len(quotes)!=2: raise ValueError('Incomplete quotes')
            t=int(time.time())
            if t<=last: time.sleep(1);continue
            signals={}
            for m,(b,a) in quotes.items():
                mid=(b+a)/2;h=hist[m];change=mid/h[-1]-1 if h else 0.;h.append(mid);trend=mid/h[0]-1 if len(h)>=10 else 0.
                signals[m]={'momentum':change,'reversal':-change,'trend':trend,'trend_reversal':-trend}
            fills=[]
            for x in agents:
                fill=x.step(t,*quotes[x.market],signals[x.market][x.family])
                if fill:fills.append(fill)
            last=t;events+=1
            with db:
                db.executemany('insert or ignore into fills values (?,?,?,?,?,?,?,?,?)',fills)
                db.executemany('insert or replace into agents values (?,?)',[(x.id,json.dumps(asdict(x))) for x in agents])
                equity=sum(x.equity(*quotes[x.market]) for x in agents)
                db.execute('insert or replace into history values (?,?)',(t,equity))
            month=datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m')
            start=int(datetime.fromisoformat(month+'-01T00:00:00+00:00').timestamp())
            monthly=dict(db.execute('select agent,sum(net) from fills where closed>=? group by agent',(start,)))
            report=dict(mode='public_quote_forward_paper',generated_at=time.time(),market_timestamp=t,accounting_currency='GBP',month=month,agents=len(agents),research_equity=equity,main_equity=500,validated_agents=0,events=events,closed_trades=sum(x.trades for x in agents),open_positions=sum(bool(x.qty) for x in agents),leaderboard=[dict(asdict(x),equity=x.equity(*quotes[x.market]),monthly_realized=monthly.get(x.id,0)) for x in agents],equity_history=[dict(t=s,equity=e) for s,e in db.execute('select * from history order by t desc limit 500').fetchall()[::-1]],recent_trades=[dict(zip(('agent','opened','closed','side','entry','exit','quantity','net','fees'),r)) for r in db.execute('select * from fills order by closed desc limit 100')],limitations=['Public REST polling, not streaming; hypothetical shorts and top-of-book fills','0.4% fees and 0.03% slippage per side','Free hosting storage is ephemeral; no automatic strategy replication'])
            p=root/'forward-report.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(report,allow_nan=False));tmp.replace(p)
            if events%30==1:print('Paper quote cycles',events,'closed',report['closed_trades'],flush=True)
        except Exception as exc:
            print('Paper feed error',type(exc).__name__,flush=True)
            for h in hist.values():h.clear()
            time.sleep(5)
        time.sleep(2)
