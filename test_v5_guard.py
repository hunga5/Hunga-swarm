"""Deterministic tests for V5 anti-churn and diagnostic behavior."""
import tempfile
import unittest
from pathlib import Path
from cloud_engine import Agent, Engine, FEE, SLIP
from strategies import BTC, XRP, MARKETS, ALL_BY_ID, BASE_REGISTRY, Quote
from test_swarm import H, q, snapshot

class ChurnTests(unittest.TestCase):
    def test_rejects_reversal_before_entry_without_fee(self):
        a=Agent(0,"quote-drift")
        up=H(btc=[q(x) for x in (100,100.05,100.1,100.2)])
        a.step(100,up,up[BTC][-1])
        self.assertEqual(a.pending_at,100)
        down=H(btc=[q(x) for x in (100,100.1,100.2,100.0)])
        a.step(103,down,down[BTC][-1])
        self.assertEqual(a.last_rejection,"thesis invalidated before entry")
        self.assertEqual(a.invalidated_entries,1)
        self.assertEqual(a.last_evaluated_at,103)
        self.assertEqual(a.qty,0)
        self.assertEqual(a.cash,500)
        self.assertEqual(a.fees,0)

    def test_cost_measurement_does_not_claim_edge(self):
        a=Agent(0,"quote-drift")
        quote=q(100,.002)
        a.step(100,H(),quote)
        expected=100*(1-quote.bid*(1-SLIP)*(1-FEE)/(quote.ask*(1+SLIP)*(1+FEE)))
        self.assertAlmostEqual(a.estimated_roundtrip_cost_pct,expected)
        self.assertGreater(expected,1.)
        self.assertEqual(a.last_action,"no matching entry signal")

    def test_persistent_signal_still_fills_and_has_telemetry(self):
        a=Agent(0,"quote-drift")
        up=H(btc=[q(x) for x in (100,100.05,100.1,100.2)])
        a.step(100,up,up[BTC][-1])
        up[BTC].append(q(100.25))
        a.step(103,up,up[BTC][-1])
        self.assertGreater(a.qty,0)
        self.assertEqual(a.last_action,"opened unqualified paper experiment")
        self.assertEqual(a.last_evaluated_at,103)

    def test_correlated_trades_are_one_event_cluster_and_costs_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            e=Engine(folder,"synthetic_test")
            parent="cross-sectional-rotation"
            ids=[s.id for s in ALL_BY_ID.values() if s.base_id==parent][:2]
            with e.db:
                for i,sid in enumerate([parent,*ids]):
                    e.db.execute("insert into fills values (?,?,?,?,?,?,?,?,?,?,?,?)",(i,sid,XRP,95,96,98,.58123,.58091,80,-.42,.40,"thesis invalidated"))
            r=e.process(100,snapshot())
            self.assertEqual(r["recent_trade_window_count"],3)
            self.assertEqual(r["recent_trade_event_clusters"],1)
            self.assertTrue(all(x["thesis"] and x["base_id"]==parent for x in r["recent_trades"]))
            self.assertAlmostEqual(r["recent_trades"][0]["gross_execution_pnl"],-.02)
            self.assertEqual(r["qualified_candidates"],0)
            self.assertTrue(all(a["last_evaluated_at"]==100 for a in r["leaderboard"]))
            e.db.close()

    def test_v5_does_not_open_v4_database(self):
        with tempfile.TemporaryDirectory() as folder:
            old=Path(folder)/"hypotheses.sqlite"
            old.write_bytes(b"do not touch")
            e=Engine(folder)
            self.assertTrue((Path(folder)/"hypotheses-v5.sqlite").exists())
            self.assertEqual(old.read_bytes(),b"do not touch")
            e.db.close()

if __name__=="__main__":
    unittest.main()
