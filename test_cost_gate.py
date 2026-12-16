import tempfile, unittest, time, json, io
from unittest.mock import patch
from pathlib import Path
from cloud_engine import Engine,TradeFeed
from strategies import Quote
from cost_gate import decide,estimates,required_move
from test_swarm import snapshot
from test_wide_markets import row,report

class CostGateTests(unittest.TestCase):
    def test_cost_and_cold_start(self):
        q=Quote(99.99,100.01,100,100)
        self.assertGreater(required_move(q,.008,.0006),required_move(q,.004,.0003))
        self.assertTrue(decide(q,.004,.0003)[0])
        self.assertFalse(decide(q,.008,.0006)[0])
        self.assertTrue(decide(q,.008,.0006,probe=True)[0])
        self.assertFalse(decide(q,.004,.0003,{"estimate":.005})[0])
        self.assertTrue(decide(q,.004,.0003,{"estimate":.03})[0])
    def test_training_excludes_future_and_collapses_duplicates(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test",expanded=True,cost_screen=True)
            data=[("probe",i,100+i*400,120+i*400,100+i*400,"quote-drift","DOGE","wide",.004,.03) for i in range(20)]
            data.extend(("funded",100+i,100,120,100,"quote-drift","DOGE","wide",.004,.03) for i in range(50))
            data.append(("probe",999,9000,12000,9000,"quote-drift","DOGE","wide",.004,-1.0))
            e.db.executemany("insert into cost_observations values (?,?,?,?,?,?,?,?,?,?)",data)
            f=estimates(e.db,10000)[("quote-drift","wide",.004)]
            self.assertEqual(f["clusters"],20);self.assertAlmostEqual(f["estimate"],.03)
            self.assertEqual(estimates(e.db,5000),{})
            self.assertNotIn(("quote-drift","fast",.004),estimates(e.db,10000))
            e.db.close()
    def test_integration_cost_screen_and_ledger(self):
        with tempfile.TemporaryDirectory() as p:
            old=Path(p)/"hypotheses-v5-wide.sqlite";old.write_bytes(b"old")
            e=Engine(p,"synthetic_test",expanded=True,cost_screen=True)
            for i in range(16):
                t=100+i*30
                rows=[row("GBP/USD",t,1.25),row("DOGE/USD",t,100*(1+.001*i))]
                if i>=5:rows.append(row("LINK/GBP",t,100*(1+.001*i)))
                r=e.process(t,snapshot(),broad_report=report(t,rows))
            self.assertGreater(r["cost_gate"]["blocked"],0)
            self.assertTrue(r["cost_gate"]["enabled"])
            self.assertTrue(all(x["entries"]==0 for x in r["market_expansion"]["activity"] if x["symbol"]=="DOGE/USD"))
            self.assertGreater(r["cost_gate"]["observation_count"],0)
            self.assertGreater(r["opportunity_audit"]["expectancy"]["clusters"],0)
            self.assertEqual(old.read_bytes(),b"old");e.db.close()
    def test_trade_feed_telemetry_rejects_stale_and_future(self):
        now=time.time();f=TradeFeed();f.start=now-100
        def packet(rows,cursor):
            return io.BytesIO(json.dumps({"error":[],"result":{"XXBTZUSD":rows,"last":cursor}}).encode())
        def printrow(t,i):return ["100",".01",t,"b","m","",i]
        with patch("cloud_engine.urllib.request.urlopen",side_effect=[packet([printrow(now-1,1)],"1"),packet([printrow(now-30,2),printrow(now+30,3),printrow(now,4)],"2")]):
            self.assertEqual(f.poll(),[]);f.last_poll=0
            self.assertEqual([x.id for x in f.poll()],[4])
        self.assertEqual(f.telemetry["seeded"],1);self.assertEqual(f.telemetry["too_old"],1)
        self.assertEqual(f.telemetry["future"],1);self.assertEqual(f.telemetry["fresh"],1)

if __name__=="__main__":unittest.main()
