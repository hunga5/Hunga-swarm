import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from perp_engine import *
MARKETS = ("PF_XBTUSD","PF_ETHUSD")  # test fixtures only

class Perps(unittest.TestCase):
    def test_same_flat_market_loses_fees_on_both_sides(self):
        q=Quote(100,100,10,10,.1,3600)
        for side in (1,-1):
            p={"side":side,"entry":execution(q,side),"quantity":1,"opened":0,"entry_fee":.4}
            result=close_value(p,q,3600,1,{0:0})
            self.assertLess(result["net"],-.8)
    def test_funding_direction_and_missing_hour(self):
        p={"side":1,"quantity":2,"opened":1800}
        self.assertAlmostEqual(funding_usd(p,5400,{0:1,3600:2}),-3)
        p["side"]=-1
        self.assertAlmostEqual(funding_usd(p,5400,{0:1,3600:2}),3)
        self.assertIsNone(funding_usd(p,5400,{0:1}))
    def test_no_provisional_candle(self):
        now=LOOKBACK*HOUR+100
        raw={"candles":[dict(time=i*HOUR*1000,open=100,high=102,low=98,close=100,volume=10) for i in range(LOOKBACK+1)]}
        self.assertEqual(candles(raw,now)[-1].t,(LOOKBACK-1)*HOUR)
    def test_long_short_horizon_persistence_and_leverage(self):
        with tempfile.TemporaryDirectory() as folder:
            t=LOOKBACK*HOUR+90;m=MARKETS[1]
            h=[Bar(i*HOUR,100,102,98,100,100) for i in range(LOOKBACK)]
            q=Quote(99.99,100.01,100,100,0,t)
            engine=Research(folder,"synthetic")
            with patch("perp_engine.signals",return_value={"persistent-trend":1,"volume-exhaustion":-1}):
                r=engine.step(t,{m:q},{m:h},1,{m:3},{})
            self.assertEqual(r["accounts"],7)
            self.assertEqual(r["distinct_hypotheses"],7)
            self.assertEqual(len(r["positions"]),2)
            self.assertEqual({p["direction"] for p in r["positions"]},{"LONG","SHORT"})
            self.assertEqual({p["leverage"] for p in r["positions"]},{2})
            self.assertTrue(all(abs(p["notional_gbp"]/p["margin_gbp"]-p["leverage"])<1e-9 for p in r["positions"]))
            engine.db.close()
            engine=Research(folder,"synthetic")
            v=t+60
            r=engine.step(v,{m:Quote(99.99,100.01,100,100,0,v)},{m:h},1,{m:3},{})
            self.assertEqual(r["closed"],0)
            self.assertEqual(len(r["positions"]),2)
            v=t+12*HOUR
            rates={i*HOUR:0 for i in range(LOOKBACK,LOOKBACK+13)}
            r=engine.step(v,{m:Quote(101.99,102.01,100,100,0,v)},{},1,{m:3},{m:rates})
            self.assertEqual(r["closed"],1)
            self.assertTrue(all(p["hold_seconds"]>=12*HOUR for p in r["recent_fills"]))
            self.assertEqual(len(r["positions"]),1)
            self.assertTrue((Path(folder)/"perp-synthetic-report.json").exists())
            self.assertFalse((Path(folder)/"perp-forward-report.json").exists())
            engine.db.close()
    def test_retired_one_x_positions_settle_but_no_new_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            t=LOOKBACK*HOUR+90;m=MARKETS[1]
            h=[Bar(i*HOUR,100,102,98,100,100) for i in range(LOOKBACK)]
            engine=Research(folder,"synthetic")
            with engine.db:
                for lev in (1,5):
                    key=f"{m}:persistent-trend:{lev}x"
                    legacy=dict(account=key,market=m,hypothesis="persistent-trend",side=1,
                                entry=100,quantity=1,opened=t,entry_fee=.4,margin_gbp=100/lev,
                                notional_gbp=100,leverage=lev,hold_hours=12)
                    engine.db.execute("INSERT INTO accounts(id,market,hypothesis,balance,position,entries,leverage) VALUES(?,?,?,?,?,1,?)",
                                      (key,m,"persistent-trend",500,json.dumps(legacy),lev))
            engine.db.close()
            engine=Research(folder,"synthetic")
            v=t+12*HOUR
            rates={i*HOUR:0 for i in range(LOOKBACK,LOOKBACK+13)}
            r=engine.step(v,{m:Quote(101.99,102.01,100,100,0,v)},{},1,{m:3},{m:rates})
            self.assertEqual(r["retired_accounts"],2)
            self.assertEqual(r["accounts"],7)
            self.assertEqual(r["closed"],2)
            self.assertEqual({p["leverage"] for p in r["recent_fills"]},{1,5})
            v+=HOUR
            new_bars=[Bar(i*HOUR,100,102,98,100,100) for i in range(13,LOOKBACK+13)]
            with patch("perp_engine.signals",return_value={"persistent-trend":1}):
                r=engine.step(v,{m:Quote(99.99,100.01,100,100,0,v)},{m:new_bars},1,{m:3},{})
            self.assertEqual(len(r["positions"]),1)
            self.assertEqual(r["positions"][0]["leverage"],2)
            self.assertEqual(engine.db.execute("SELECT SUM(entries) FROM accounts WHERE leverage=1").fetchone()[0],1)
            engine.db.close()
    def test_intra_hour_signal_can_enter_late_not_before_trigger(self):
        with tempfile.TemporaryDirectory() as d:
            engine=Research(d,"synthetic")
            t=LOOKBACK*HOUR+1800;m=MARKETS[0]
            h=[Bar(i*HOUR,100,102,98,100,100) for i in range(LOOKBACK)]
            r=engine.step(t,{m:Quote(100,100,100,100,0,t)},{m:h},1,{m:3},{})
            self.assertEqual(r["active"],0)
            self.assertEqual(r["scan_count"],1)
            # Fresh movement later in same hour triggers an actual new decision.
            t+=5
            r=engine.step(t,{m:Quote(104,104,100,100,0,t)},{m:h},1,{m:3},{})
            self.assertEqual(r["active"],1)
            self.assertEqual(r["positions"][0]["opened"],t)
            self.assertEqual(r["positions"][0]["direction"],"LONG")
            self.assertEqual(r["positions"][0]["hold_hours"],12)
            self.assertEqual(r["scan_count"],2)
            engine.db.close()
    def test_cost_block_can_retry_in_same_hour_without_churn(self):
        with tempfile.TemporaryDirectory() as d:
            engine=Research(d,"synthetic")
            t=LOOKBACK*HOUR+1200;m=MARKETS[0]
            h=[Bar(i*HOUR,100,102,98,100,100) for i in range(LOOKBACK)]
            q=Quote(103,105,100,100,0,t)
            r=engine.step(t,{m:q},{m:h},1,{m:3},{})
            self.assertEqual(r["active"],0)
            self.assertTrue(any(a["entry_status"]=="blocked by cost" for a in r["account_status"]))
            t+=5
            r=engine.step(t,{m:Quote(104,104,100,100,0,t)},{m:h},1,{m:3},{})
            self.assertEqual(r["active"],1)
            t+=5
            r=engine.step(t,{m:Quote(104,104,100,100,0,t)},{m:h},1,{m:3},{})
            self.assertEqual(len(r["positions"]),1)
            self.assertEqual(sum(a["entries"] for a in r["account_status"]),1)
            engine.db.close()
    def test_stale_quote_and_missing_context_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            engine=Research(d,"synthetic")
            t=LOOKBACK*HOUR+700;m=MARKETS[0]
            h=[Bar(i*HOUR,100,105,95,100,100) for i in range(LOOKBACK)]
            r=engine.step(t,{m:Quote(110,110,100,100,0,t-100)},{m:h},1,{m:3},{})
            self.assertEqual(r["active"],0)
            with self.assertRaisesRegex(ValueError,"duplicate"):
                engine.step(t,{m:Quote(110,110,100,100,0,t)},{m:h},1,{m:3},{})
            t+=5
            r=engine.step(t,{m:Quote(110,110,100,100,0,t)},{m:h[:-1]},1,{m:3},{})
            self.assertEqual(r["active"],0)
            engine.db.close()
    def test_existing_database_is_migrated_without_balance_reset(self):
        with tempfile.TemporaryDirectory() as d:
            db=sqlite3.connect(Path(d)/"perp-synthetic.sqlite")
            db.execute("CREATE TABLE accounts(id TEXT PRIMARY KEY,market TEXT,hypothesis TEXT,balance REAL,last_bar INTEGER DEFAULT 0,position TEXT,entries INTEGER DEFAULT 0,leverage INTEGER NOT NULL)")
            db.execute("INSERT INTO accounts(id,market,hypothesis,balance,leverage) VALUES(?,?,?,?,?)",(MARKETS[0]+":persistent-trend:5x",MARKETS[0],"persistent-trend",487.5,5))
            db.commit();db.close()
            engine=Research(d,"synthetic")
            a=engine.db.execute("SELECT * FROM accounts WHERE id=?",(MARKETS[0]+":persistent-trend:5x",)).fetchone()
            self.assertEqual(a["balance"],487.5)
            self.assertEqual(a["entry_bucket"],-1)
            engine.db.close()
    def test_dashboard_root_query_and_report(self):
        import dashboard
        from http.server import ThreadingHTTPServer
        from threading import Thread
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"perp_dashboard.html").write_text("PERPS")
            (root/"perp-forward-report.json").write_text('{"mode":"public_perpetual_forward_paper"}')
            with patch.object(dashboard,"ROOT",root):
                server=ThreadingHTTPServer(("127.0.0.1",0),dashboard.PerpHandler)
                thread=Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    url=f"http://127.0.0.1:{server.server_port}"
                    self.assertEqual(urlopen(url+"/?view=perps").read(),b"PERPS")
                    self.assertEqual(json.load(urlopen(url+"/api/report"))["mode"],"public_perpetual_forward_paper")
                finally: server.shutdown();server.server_close();thread.join()

if __name__=="__main__": unittest.main()
