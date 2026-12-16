import tempfile
import unittest
from broad_research import BroadResearch, event, NAMES, flat_cost

def report(t,markets):
    return {"observed_at":t,"pairs":[{"id":k,"venue_status":"online","scan_state":"quote observed",
                                     "bid":v*.9999,"ask":v*1.0001,"bid_size":20.,"ask_size":20.} for k,v in markets.items()]}

class BroadTests(unittest.TestCase):
    def test_distinct_hypotheses(self):
        cost=flat_cost(99.99,100.01)
        self.assertIsNotNone(event(NAMES[0],[100,100,101,102,103,104],cost))
        self.assertIsNone(event(NAMES[1],[100,100,101,102,103,104],cost))
        self.assertIsNotNone(event(NAMES[1],[100,98,96,95,95.1,96],cost))
        self.assertIsNone(event(NAMES[0],[100,98,96,95,95.1,96],cost))

    def test_full_pair_evaluation_and_positive_fixture_not_evidence(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            for i,v in enumerate([100,100,101,102,103,104,105,108,109]):
                r=e.process(report(100+30*i,{"ANYUSD":v,"OTHERGBP":100.}))
            self.assertEqual(r["hypotheses"][0]["evaluated_pairs_this_cycle"],2)
            self.assertEqual(r["hypotheses"][1]["evaluated_pairs_this_cycle"],2)
            self.assertEqual(r["hypotheses"][0]["total_evaluations"],18)
            self.assertEqual(r["hypotheses"][0]["closed"],1)
            self.assertEqual(r["hypotheses"][0]["positive_closes"],1)
            self.assertGreater(r["recent_outcomes"][0]["net_return"],0.)
            self.assertEqual(r["qualified_candidates"],0)
            e.db.close()
            e=BroadResearch(p)
            self.assertEqual(e.summary()["hypotheses"][0]["closed"],1)
            self.assertEqual(e.process(report(340,{"ANYUSD":109.}))["hypotheses"][0]["total_evaluations"],18)
            e.db.close()

    def test_gap_rejects_pending_and_keeps_unmarked_positions(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            for i,v in enumerate([100,100,101,102,103,104]):
                e.process(report(100+30*i,{"ANYUSD":v}))
            self.assertTrue(e.states[("ANYUSD",NAMES[0])]["pending"])
            r=e.process(report(500,{"ANYUSD":105}))
            self.assertEqual(r["hypotheses"][0]["rejected"],1)
            self.assertEqual(r["hypotheses"][0]["open_shadow_positions"],0)
            e.db.close()

    def test_unavailable_open_position_is_not_fabricated_closed(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            for i,v in enumerate([100,100,101,102,103,104,105]):
                e.process(report(100+30*i,{"ANYUSD":v}))
            self.assertTrue(e.states[("ANYUSD",NAMES[0])]["position"])
            r=e.process(report(310,{}))
            self.assertEqual(r["hypotheses"][0]["open_shadow_positions"],1)
            self.assertEqual(r["hypotheses"][0]["closed"],0)
            self.assertEqual(r["hypotheses"][0]["evaluated_pairs_this_cycle"],0)
            self.assertIn("unmarked",e.states[("ANYUSD",NAMES[0])]["action"])
            e.db.close()

    def test_no_depth_no_experiment(self):
        with tempfile.TemporaryDirectory() as p:
            e=BroadResearch(p)
            r=report(100,{"ANYUSD":1})
            r["pairs"][0]["bid_size"]=None
            result=e.process(r)
            self.assertEqual(result["hypotheses"][0]["total_evaluations"],0)
            e.db.close()

if __name__=="__main__":
    unittest.main()
