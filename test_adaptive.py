"""Synthetic paper-only tests for opportunity-specific construction and settlement."""
import tempfile
import unittest
from unittest.mock import patch

from perp_engine import (Bar, HOUR, LOOKBACK, Quote, Research, FEE, SLIP, POSITION_FRACTION,
                         MAX_ENTRY_COST, close_value)
from perp_risk import proposal

NOW = HOUR*LOOKBACK + 60
M = "PF_ETHUSD"
SPEC = dict(precision=5, tick=.01, max_size=1000., tiers=[(0,.05,.025)])
ACCOUNT = dict(id="probe", hypothesis="persistent-trend", market=M, balance=500.)


def bars(width):
    return [Bar(i*HOUR,100,100+width/2,100-width/2,100,10) for i in range(LOOKBACK)]


def make(width=1., side=1, rate=0., spec=SPEC, allocation="prioritize"):
    learning = dict(confidence=1., risk_scale=1., forecast_net=.004,
                    mean_gross=.006, allocation=allocation)
    q = Quote(99.99,100.01,100,100,rate,NOW)
    return proposal(ACCOUNT,q,bars(width),spec,NOW,1.,side,12,learning,{},
                    fee=FEE,slip=SLIP,max_cost=MAX_ENTRY_COST,margin_cap=POSITION_FRACTION)[0]


class Adaptive(unittest.TestCase):
    def test_direction_and_tick_costs(self):
        for side in (-1,1):
            p = make(side=side)
            self.assertGreater(side*(p["entry"]-100), .1)
            self.assertGreater(side*(p["target_price"]-p["entry"]),0)
            self.assertLess(side*(p["stop_price"]-p["entry"]),0)
            self.assertIn(M,p["thesis"])
            result = close_value(p,Quote(99.99,100.01,100,100,0,NOW),NOW,1.,{})
            self.assertAlmostEqual(result["net"],-p["cost_fraction"]*p["notional_gbp"])
            self.assertAlmostEqual(result["fees"],FEE*p["quantity"]*(p["entry"]+result["exit"]))

    def test_leverage_limits_and_variable_duration(self):
        quiet, noisy = make(.5), make(8)
        self.assertEqual(quiet["leverage"],20)
        self.assertLessEqual(make(.5,allocation="reduce")["leverage"],5)
        self.assertLess(noisy["leverage"],quiet["leverage"])
        self.assertLess(noisy["hold_hours"],quiet["hold_hours"])
        tiered = make(.5,spec={**SPEC,"tiers":[(0,.05,.025),(50,.5,.25)]})
        self.assertLessEqual(tiered["leverage"],2)
        for p in (quiet,noisy,tiered):
            self.assertLessEqual(p["margin_gbp"],500*POSITION_FRACTION)
            self.assertGreater(p["liquidation_buffer"],abs(p["stop_price"]/p["entry"]-1))

    def test_adverse_funding_and_size_floor(self):
        self.assertIsNone(make(rate=.1))
        self.assertIsNotNone(make(rate=.1,side=-1))
        self.assertIsNone(make(spec={**SPEC,"max_size":.000001}))

    def test_stop_latches_and_reset_replaces_hourly_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            e = Research(folder,"synthetic")
            self.addCleanup(e.db.close)
            def scan(dt,px,signal,qty=100):
                q = Quote(px,px,qty,qty,0,NOW+dt)
                with patch("perp_engine.signals",return_value=signal):
                    return e.step(NOW+dt,{M:q},{M:bars(1)},1.,{M:SPEC},{})
            signal = {"persistent-trend":1}
            opened = scan(0,100,signal)["positions"][0]
            self.assertIsNone(opened["expected_net"])
            self.assertEqual(scan(5,98,signal,.00001)["closed"],0)
            fill = scan(10,100,signal)["recent_fills"][0]
            self.assertEqual(fill["reason"],"thesis stop")
            self.assertEqual(fill["thesis"],opened["thesis"])
            self.assertFalse(fill["thesis_correct"])
            self.assertFalse(scan(15,100,signal)["positions"])
            scan(20,100,{})
            self.assertEqual(len(scan(45,100,signal)["positions"]),1)
            result = scan(50,40,signal)["recent_fills"][0]
            self.assertEqual(result["reason"],"modeled margin breach")
            self.assertGreater(result["liquidation_fee"],0)
            self.assertAlmostEqual(result["net"],result["gross"]-result["fees"]+result["funding"])
