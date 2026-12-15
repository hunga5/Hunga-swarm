import json, math, tempfile, threading, unittest, urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from strategies import *
from cloud_engine import Engine, Agent, CAPACITY, FEE, SLIP, parse_quotes, parse_trades, TradeFeed
import dashboard

def q(mid=100.,spread=.0004,b=10.,a=10.):
    return Quote(mid*(1-spread/2),mid*(1+spread/2),b,a)

def H(btc=None,eth=None,new=None,previous=None):
    return {BTC:btc or [q()]*40,ETH:eth or [q()]*40,"trade_new":new or [],"trade_previous":previous or []}

def print_trade(i,price=100,size=.001,side="b",timestamp=100):
    return Trade(i,timestamp,price,size,side)

class StrategyTests(unittest.TestCase):
    def test_each_distinct_trigger_and_neutral(self):
        cases={
            "quote-drift":H(btc=[q(x) for x in [100,100.05,100.1,100.2]]),
            "sell-exhaustion":H(eth=[q(x) for x in [100,99.6,99.5,99.6]]),
            "range-break":H(btc=[q()]*20+[q(100.2)]),
            "failed-down-break":H(eth=[q()]*20+[q(99.8),q(100.04)]),
            "queue-imbalance":H(btc=[q(b=10,a=1)]*3),
            "ask-queue-depletion":H(eth=[q(b=10,a=10),q(b=10,a=1)]),
            "spread-shock-recovery":H(btc=[q()]*10+[q(99.7,.003),q(99.8)]),
            "btc-leads-eth":H(btc=[q(),q(),q(),q(100.3)],eth=[q()]*4),
            "eth-relative-reversion":H(btc=[q()]*31,eth=[q()]*29+[q(99.4),q(99.5)]),
            "bid-led-reprice":H(btc=[Quote(99.9,100.1,10,10),Quote(100.02,100.1,10,10)]),
            "usd-buy-flow":H(new=[print_trade(i,100+i*.01) for i in range(4)]),
            "usd-block-follow":H(previous=[print_trade(i) for i in range(12)],new=[print_trade(12,100,.02)]),
            "usd-sell-absorption":H(previous=[print_trade(i,100,.001,"s") for i in range(5)],new=[print_trade(5,100.01),print_trade(6,100.03,.001,"s"),print_trade(7,100.04)]),
        }
        self.assertEqual(set(cases),set(BY_ID))
        self.assertEqual(len(REGISTRY),len({s.signal for s in REGISTRY}))
        signatures=set()
        for s in REGISTRY:
            with self.subTest(strategy=s.id):
                self.assertTrue(s.signal(cases[s.id],s.market))
                self.assertFalse(s.signal(H(),s.market))
                self.assertFalse(s.signal({BTC:[q()],ETH:[q()]},s.market))
                sig=tuple(bool(s.signal(case,s.market)) for case in cases.values())
                self.assertNotIn(sig,signatures,"Fixtures show duplicate behavior")
                signatures.add(sig)

    def test_parse_kraken_and_reject_invalid(self):
        row={"b":["99","1","2.5"],"a":["100","1","3.5"]}
        raw={"error":[],"result":{"XXBTZGBP":row,"XETHZGBP":row}}
        self.assertEqual(parse_quotes(raw)[BTC],Quote(99,100,2.5,3.5))
        for bad in ({"error":["bad"]}, {"error":[],"result":{"XXBTZGBP":row}},
                    {"error":[],"result":{"XXBTZGBP":{"a":["nan","1","1"],"b":["99","1","1"]},"XETHZGBP":row}}):
            with self.assertRaises(ValueError):parse_quotes(bad)

class AccountingTests(unittest.TestCase):
    def test_entry_exit_costs_and_size(self):
        s=BY_ID["quote-drift"]
        a=Agent(0,s.id);h=H(btc=[q(x) for x in [100,100.05,100.1,100.2]])
        self.assertIsNone(a.step(100,h,h[BTC][-1]))
        self.assertEqual(a.pending_at,100);self.assertEqual(a.qty,0)
        a.step(101,h,q(100.2,a=.00001));self.assertEqual(a.qty,0)
        a.step(102,h,h[BTC][-1]);a.step(103,h,q(100.25))
        self.assertGreater(a.qty,0);self.assertGreater(a.cash,0)
        self.assertLess(a.cash,500);self.assertEqual(a.signal_at,102)
        self.assertLess(a.equity(q(100.25)),500)
        self.assertIsNone(a.step(103+s.hold_seconds,h,q(102)))
        self.assertGreater(a.exit_pending_at,0)
        self.assertIsNone(a.step(104+s.hold_seconds,h,q(102,b=.00001)))
        f=a.step(105+s.hold_seconds,h,q(102))
        self.assertEqual(a.qty,0);self.assertEqual(a.trades,1)
        self.assertAlmostEqual(a.cash-500,f[9]);self.assertAlmostEqual(a.fees,f[10])

    def test_stale_signal_does_not_fill(self):
        a=Agent(0,"quote-drift",pending_at=10)
        a.step(40,H(),q());self.assertEqual(a.qty,0);self.assertEqual(a.pending_at,0)

    def test_cohort_restart_report_and_gap(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test")
            for t,x in enumerate([100,100.05,100.1,100.2,100.25],100):
                r=e.process(t,{BTC:q(x),ETH:q()})
            self.assertEqual(r["implemented_strategies"],len(REGISTRY))
            self.assertEqual(r["reserved_agents"],CAPACITY-len(REGISTRY))
            self.assertEqual(len(r["leaderboard"]),CAPACITY)
            self.assertEqual(r["forward_active_agents"],0)
            self.assertEqual(r["main_equity"],500)
            self.assertGreater(r["open_positions"],0)
            self.assertLess(r["research_equity"],CAPACITY*500)
            old_epoch=e.epoch;old_equity=r["research_equity"];e.db.close()
            e=Engine(p,"synthetic_test")
            self.assertEqual(e.epoch,old_epoch)
            self.assertIsNone(e.process(104,{BTC:q(),ETH:q()}))
            r=e.process(200,{BTC:q(100.25),ETH:q()})
            self.assertAlmostEqual(r["research_equity"],old_equity)
            r=e.process(201,{BTC:q(100.25),ETH:q()})
            self.assertGreater(r["closed_trades"],0)
            self.assertIn("quote-drift",{f["strategy"] for f in r["recent_trades"]})
            e.process(400,{BTC:q(100.25),ETH:q()})
            r=e.process(401,{BTC:q(100.25),ETH:q()})
            self.assertEqual(r["open_positions"],0)
            self.assertFalse((Path(p)/"forward-report.json").exists())
            e.db.close()

    def test_failed_transaction_rollback(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test");e.process(100,{BTC:q(),ETH:q()})
            e.db.execute("create trigger fail_history before insert on history begin select raise(abort,'test failure');end;")
            before=[a.evaluated for a in e.agents]
            with self.assertRaises(Exception):e.process(101,{BTC:q(),ETH:q()})
            self.assertEqual(e.last,100)
            self.assertEqual([a.evaluated for a in e.agents],before)
            self.assertEqual(e.db.execute("select count(*) from history").fetchone()[0],1)
            e.db.close()

class TradeFlowTests(unittest.TestCase):
    def test_trade_parse_and_dedup_forward_entries(self):
        cursor,rows=parse_trades({"error":[],"result":{"XXBTZUSD":[["100",".01",100,"b","m","",1]],"last":"1001"}})
        self.assertEqual(cursor,"1001");self.assertEqual(rows,[Trade(1,100,100,.01,"b")])
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test")
            trades=[print_trade(i,100+i*.02,.002,timestamp=100) for i in range(4)]
            r=e.process(100,{BTC:q(),ETH:q()},trades)
            self.assertEqual(r["forward_trade_prints"],4)
            self.assertEqual(r["signals"],1)
            r=e.process(101,{BTC:q(),ETH:q()},trades)
            self.assertEqual(r["forward_trade_prints"],4)
            a=next(x for x in r["leaderboard"] if x["family"]=="usd-buy-flow")
            self.assertEqual(a["entries"],1)
            self.assertEqual(a["signals"],1)
            self.assertEqual(r["forward_active_agents"],0)
            e.db.close()

    def test_trade_feed_discards_first_batch_and_duplicates(self):
        import io,time
        now=time.time()
        def raw(trades,cursor):
            return io.BytesIO(json.dumps({"error":[],"result":{"XXBTZUSD":trades,"last":cursor}}).encode())
        a=["100",".01",now,"b","m","",1];b=["101",".01",now+.1,"b","m","",2]
        f=TradeFeed();f.start=now-1
        with patch("cloud_engine.urllib.request.urlopen",side_effect=[raw([a],"1001"),raw([a,b],"1002"),raw([b],"1002")]):
            self.assertEqual(f.poll(),[])
            f.last_poll=0;self.assertEqual([x.id for x in f.poll()],[2])
            f.last_poll=0;self.assertEqual(f.poll(),[])

class HttpTests(unittest.TestCase):
    def test_routes(self):
        with tempfile.TemporaryDirectory() as p:
            root=Path(p);(root/"dashboard.html").write_text("HUNGA SWARM")
            (root/"forward-report.json").write_text('{"mode":"public_quote_forward_paper","market_timestamp":100}')
            with patch.object(dashboard,"ROOT",root):
                server=ThreadingHTTPServer(("127.0.0.1",0),dashboard.Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                url=f"http://127.0.0.1:{server.server_port}"
                try:
                    for method,path in [("GET","/"),("GET","/?view=research"),("HEAD","/?view=research"),("GET","/api/report?x=1")]:
                        with urllib.request.urlopen(urllib.request.Request(url+path,method=method)) as f:
                            self.assertEqual(f.status,200)
                            if method=="HEAD":self.assertEqual(f.read(),b"")
                            elif path.startswith("/api"):self.assertEqual(json.load(f)["market_timestamp"],100)
                            else:self.assertIn(b"HUNGA SWARM",f.read())
                finally:server.shutdown();server.server_close();thread.join()
if __name__=="__main__": unittest.main()
