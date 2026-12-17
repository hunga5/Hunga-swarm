import sqlite3,tempfile,unittest
from strategies import STRUCTURAL_REGISTRY,Quote,parity_entry,residual_entry,dormant_quote_entry,asymmetric_impact
from market_survey import session_counter
from cloud_engine import Engine
from wide_markets import Router
from passive_benchmark import SCHEMA,start,due_exits,summary
from test_swarm import snapshot
from test_wide_markets import row,report

def q(mid):return Quote(mid*.9999,mid*1.0001,100000,100000)

class StructuralTests(unittest.TestCase):
    def test_explicit_signals_and_missing_data(self):
        m="x"
        self.assertTrue(parity_entry({"parity":[.019,.018,.016]},m))
        self.assertFalse(parity_entry({"parity":[.019,None,.016]},m))
        self.assertTrue(dormant_quote_entry({m:[q(x) for x in [100,99.5,98.5,97.9,98.2]],"transaction_deltas":[0,0,0,2]},m))
        self.assertFalse(dormant_quote_entry({m:[q(x) for x in [100,99.5,98.5,97.9,98.2]],"transaction_deltas":[0,None,0,2]},m))
        p=100;qs=[q(p)]
        for r in [.005,-.001]*6:p*=1+r;qs.append(q(p))
        self.assertTrue(asymmetric_impact({m:qs[:-1]+[q(qs[-2].mid*1.005)],"volume_deltas":[10]*12},m))
        # OLS fixture: history varies BTC and asset together, then negative asset-specific innovation and partial recovery.
        a=b=100.;pairs=[(a,b)]
        for i in range(24):
            r=.002 if i%2 else -.002;b*=1+r;a*=1+1.3*r;pairs.append((a,b))
        b*=1.001;a*=.98;pairs.append((a,b));b*=1.001;a*=1.005;pairs.append((a,b))
        self.assertTrue(residual_entry({"beta_pairs":pairs},m))
        self.assertFalse(residual_entry({"beta_pairs":pairs[:10]},m))
    def test_counter_reset_and_gap(self):
        router=Router(True)
        def rows(t,n):
            r=row("DOGE/GBP",t);r.update(session_trade_count=n,session_volume=n*2);return report(t,[r])
        router.ingest(rows(86370,10),86370)
        router.ingest(rows(86400,1),86400)
        e=router.context["Kraken:DOGE/GBP"]
        self.assertIsNone(e["transaction_deltas"][-1])
        router.ingest(rows(86430,1),86430)
        self.assertEqual(router.context["Kraken:DOGE/GBP"]["transaction_deltas"][-1],0)
        router.ingest(rows(86600,10),86600)
        self.assertIsNone(router.context["Kraken:DOGE/GBP"]["transaction_deltas"][-1])
        self.assertEqual(session_counter({"t":[0,10]},"t",True),0)
        self.assertIsNone(session_counter({"t":[-1]},"t",True))
    def test_engine_parity_fill_and_baseline_persist(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test",expanded=True,cost_screen=True,probe_validation=True,structural=True)
            for i,alt in enumerate([103,102.8,102.6,102.4,100,100]):
                t=100+i*30
                rows=[row("GBP/USD",t,1.25),row("DOGE/GBP",t,100),row("DOGE/USD",t,alt*1.25)]
                r=e.process(t,snapshot(),broad_report=report(t,rows))
            parity=next(x for x in r["structural_research"]["programs"] if x["id"]=="cross-fiat-parity-dislocation")
            self.assertEqual(parity["entries"],1);self.assertEqual(parity["closed"],1)
            self.assertGreaterEqual(r["probe_view"]["closed"],1)
            self.assertTrue(any(x["strategy"]=="cross-fiat-parity-dislocation" for x in r["probe_view"]["recent_trades"]))
            self.assertEqual(r["probe_view"]["wins"]+r["probe_view"]["losses"],r["probe_view"]["closed"])
            self.assertEqual(r["recent_trades"],[])
            self.assertEqual(r["structural_research"]["passive"]["pending"],1)
            self.assertEqual(r["structural_research"]["new_hypotheses"],4)
            self.assertEqual(r["base_mechanisms"],25)
            self.assertEqual(r["conditional_challengers"],975)
            self.assertEqual(len(e.agents),1000)
            self.assertEqual(len(e.probes),256)
            self.assertEqual(r["structural_research"]["new_forward_active"],0)
            self.assertEqual(sum(x.entries for x in e.agents),0)
            e.db.close()
            e=Engine(p,"synthetic_test",expanded=True,cost_screen=True,probe_validation=True,structural=True)
            t=2000;rows=[row("GBP/USD",t,1.25),row("DOGE/GBP",t,102),row("DOGE/USD",t,102*1.25)]
            r=e.process(t,snapshot(),broad_report=report(t,rows))
            self.assertEqual(r["structural_research"]["passive"]["matched"],1)
            self.assertEqual(r["structural_research"]["passive"]["pending"],0)
            e.db.close()

if __name__=="__main__":unittest.main()
