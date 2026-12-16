import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from broad_research import BroadResearch, NAMES
from research_replay import replay
from test_broad_research import report

class ReplayTests(unittest.TestCase):
    def test_read_only_deterministic_split_and_no_cross_boundary_trade(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            # Momentum entry pending at the boundary: holdout starts flat.
            for i,v in enumerate([100,100,101,102,103,104,105,108,109,110,111,112]):
                e.process(report(100+30*i,{"A":v,"B":v}))
            e.db.close()
            source=Path(p)/"market-research-v5.sqlite"
            before=hashlib.sha256(source.read_bytes()).hexdigest()
            a=replay(source,100,280,460)
            b=replay(source,100,280,460)
            self.assertEqual(a,b)
            self.assertEqual(a["qualified_candidates"],0)
            self.assertEqual(a["train"]["hypotheses"][0]["pending_at_boundary"],2)
            self.assertEqual(a["holdout"]["hypotheses"][0]["closed"],0)
            self.assertEqual(a["train"]["cycles"],6)
            self.assertEqual(a["holdout"]["cycles"],6)
            self.assertEqual(before,hashlib.sha256(source.read_bytes()).hexdigest())

    def test_preserves_empty_cycles_and_rejects_corrupt_journal(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            e.process(report(100,{"A":100}))
            e.process({"observed_at":130,"pairs":[],"error":"timeout"})
            e.process(report(160,{"A":100}))
            e.process(report(190,{"A":100}))
            e.db.close()
            source=Path(p)/"market-research-v5.sqlite"
            r=replay(source,100,160,220)
            self.assertEqual(r["train"]["feed_error_cycles"],1)
            self.assertEqual(r["train"]["zero_eligible_cycles"],1)
            with sqlite3.connect(source) as d:
                d.execute("delete from observations where t=160")
            with self.assertRaisesRegex(ValueError,"inconsistent quote"):
                replay(source,100,160,220)

    def test_missing_cycle_restarts_thesis_warmup(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            for i,v in enumerate([100,100,101,102,103]):
                e.process(report(100+30*i,{"A":v}))
            e.process(report(250,{}))
            e.process(report(280,{"A":104}))
            self.assertEqual(e.states[("A",NAMES[0])]["signals"],0)
            self.assertEqual(e.states[("A",NAMES[0])]["action"],"warming contiguous history")
            e.db.close()

    def test_correlated_closures_count_as_one_time_cluster(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            for i,v in enumerate([100,100,101,102,103,104,105,108,109,109,109]):
                e.process(report(100+30*i,{"A":v,"B":v}))
            e.db.close()
            r=replay(Path(p)/"market-research-v5.sqlite",100,400,430)
            a=r["train"]["hypotheses"][0]
            self.assertEqual(a["closed"],2)
            self.assertEqual(a["time_clusters"],1)
            self.assertGreater(a["mean_fee_return_pct"],0)
            self.assertAlmostEqual(a["mean_pre_fee_execution_return_pct"]-a["mean_fee_return_pct"],a["mean_net_return_pct"])
            self.assertEqual(r["holdout"]["hypotheses"][0]["closed"],0)

    def test_rejects_unjournaled_inputs(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            e.process(report(100,{"A":100}))
            e.process(report(160,{"A":100}))
            e.db.execute("insert into observations values (130,'A',99,100,1,1)")
            e.db.commit();e.db.close()
            with self.assertRaisesRegex(ValueError,"unjournaled"):
                replay(Path(p)/"market-research-v5.sqlite",100,160,220)

if __name__=="__main__":
    unittest.main()
