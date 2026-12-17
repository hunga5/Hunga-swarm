"""Synthetic fixtures, never written to the forward ledger."""
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from perp_learning import DAY, evidence, summary


class Learning(unittest.TestCase):
    now = DAY*100

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"fixture.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE fills(id INTEGER PRIMARY KEY, data TEXT)")

    def add(self, age=20, **kwargs):
        opened = self.now - age*DAY
        row = dict(hypothesis="trend", market="PF_ETHUSD", side=1, opened=opened,
                   closed=opened+3600, gross=2, net=1, notional_gbp=100, fee_rate=.0005)
        row.update(kwargs)
        self.db.execute("INSERT INTO fills(data) VALUES(?)", (json.dumps(row),))

    def score(self, **kw):
        return evidence(self.db, "trend", 1, self.now, **kw)

    def test_strict_timestamp_cost_regime_and_corrupt_exclusions(self):
        self.add(closed=self.now)
        self.add(closed=self.now+1)
        self.add(notional_gbp=0)
        self.add(91)
        self.add(net=float("nan"))
        self.add(fee_rate=.004)
        self.add(side=-1)
        self.assertEqual(self.score()["clusters"], 0)
        result = summary(self.db, self.now)
        self.assertEqual((result["clusters"], result["excluded"]), (2, 5))
        json.dumps(result, allow_nan=False)

    def test_parent_and_side_clustering_notional_and_restart(self):
        self.add()
        self.add(hypothesis="trend__clone", net=-3, notional_gbp=300)
        self.add(market="PF_XBTUSD", net=4)
        self.add(side=-1)
        r = self.score()
        self.assertEqual(r["clusters"], 2)
        self.assertEqual(r["train_blocks"], 1)
        self.assertAlmostEqual(r["mean_net"], .02)
        self.assertIsNone(r["forecast_net"])
        self.db.commit()
        reopened = sqlite3.connect(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(r, evidence(reopened, "trend", 1, self.now))

    def test_late_closes_do_not_cross_boundaries_or_count_overlaps(self):
        self.add(30, closed=self.now-28*DAY)
        self.add(29)
        self.add(28)
        self.add(15, closed=self.now-14*DAY)
        self.add(4, closed=self.now-2*DAY)
        r = self.score()
        self.assertEqual(r["train_blocks"], 2)
        self.assertEqual(r["boundary_exclusions"], 2)
        self.assertEqual(r["test_blocks"], 0)
        self.assertEqual(r["validation_blocks"], 0)

    def test_local_losses_trim_only_affected_market(self):
        for age in range(20, 23):
            self.add(age, net=-.1)
            self.add(age, market="PF_XBTUSD", net=3)
        self.assertEqual(self.score(market="PF_ETHUSD")["risk_scale"], .25)
        self.assertEqual(self.score(market="PF_XBTUSD")["risk_scale"], .5)

    def test_correlated_wins_do_not_gain_priority(self):
        for i in range(100):
            self.add(market="PF_%sUSD" % i)
        self.assertEqual(self.score()["allocation"], "explore")
        self.assertIsNone(self.score()["lower_net"])

    def test_holdout_only_scores_frozen_forecasts(self):
        for age in range(20, 40):
            self.add(age)
        self.assertEqual(self.score()["allocation"], "explore")
        for age in range(5, 10):
            self.add(age)
        r = self.score()
        self.assertEqual(r["allocation"], "prioritize")
        self.add(2, net=-10, expected_net=.01, learning={"forecast_net": .02})
        s = self.score()
        self.assertEqual(r["risk_scale"], s["risk_scale"])
        self.assertAlmostEqual(s["forecast_mae"], .11)
        self.assertAlmostEqual(s["cash_mae"], .10)
        self.assertAlmostEqual(s["test_net"], -.10)
        self.assertAlmostEqual(s["mean_net"], .01)

    def test_repeated_loss_after_charges_reduces_probe(self):
        for age in range(20, 25):
            self.add(age, gross=.05, net=-.10)
        r = self.score()
        self.assertEqual(r["cost_erased_blocks"], 5)
        self.assertEqual(r["allocation"], "reduce")
        self.assertLess(r["risk_scale"], .5)
