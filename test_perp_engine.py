import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from perp_engine import *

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
            self.assertEqual(r["accounts"],29)
            self.assertEqual(r["distinct_hypotheses"],5)
            self.assertEqual(len(r["positions"]),2)
            self.assertEqual({p["direction"] for p in r["positions"]},{"LONG","SHORT"})
            self.assertEqual({p["leverage"] for p in r["positions"]},{5})
            self.assertTrue(all(abs(p["notional_gbp"]/p["margin_gbp"]-5)<1e-9 for p in r["positions"]))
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
            with patch("perp_engine.LEVERAGES",(1,5)):
                engine=Research(folder,"synthetic")
                with patch("perp_engine.signals",return_value={"persistent-trend":1}):
                    old=engine.step(t,{m:Quote(99.99,100.01,100,100,0,t)},{m:h},1,{m:3},{})
                self.assertEqual(len(old["positions"]),2)
                engine.db.close()
            engine=Research(folder,"synthetic")
            v=t+12*HOUR
            rates={i*HOUR:0 for i in range(LOOKBACK,LOOKBACK+13)}
            r=engine.step(v,{m:Quote(101.99,102.01,100,100,0,v)},{},1,{m:3},{m:rates})
            self.assertEqual(r["retired_accounts"],29)
            self.assertEqual(r["accounts"],29)
            self.assertEqual(r["closed"],2)
            self.assertEqual({p["leverage"] for p in r["recent_fills"]},{1,5})
            v+=HOUR
            new_bars=[Bar(i*HOUR,100,102,98,100,100) for i in range(13,LOOKBACK+13)]
            with patch("perp_engine.signals",return_value={"persistent-trend":1}):
                r=engine.step(v,{m:Quote(99.99,100.01,100,100,0,v)},{m:new_bars},1,{m:3},{})
            self.assertEqual(len(r["positions"]),1)
            self.assertEqual(r["positions"][0]["leverage"],5)
            self.assertEqual(engine.db.execute("SELECT SUM(entries) FROM accounts WHERE leverage=1").fetchone()[0],1)
            engine.db.close()
    def test_stale_or_late_entry_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            engine=Research(d,"synthetic")
            t=LOOKBACK*HOUR+700;m=MARKETS[0]
            h=[Bar(i*HOUR,100,105,95,100,100) for i in range(LOOKBACK)]
            with patch("perp_engine.signals",return_value={"persistent-trend":1}):
                r=engine.step(t,{m:Quote(100,100,100,100,0,t)},{m:h},1,{m:3},{})
            self.assertEqual(r["active"],0)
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
