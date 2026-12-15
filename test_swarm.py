import json, math, tempfile, threading, unittest, urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from strategies import *
from cloud_engine import Engine, Agent, CAPACITY, FEE, SLIP, parse_quotes
import dashboard

def q(mid=100.,spread=.0004,b=10.,a=10.):
    return Quote(mid*(1-spread/2),mid*(1+spread/2),b,a)

def H(btc=None,eth=None):
    return {BTC:btc or [q()]*40,ETH:eth or [q()]*40}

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
            self.assertEqual(r["implemented_strategies"],10)
            self.assertEqual(r["reserved_agents"],990)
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
