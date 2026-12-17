"""Synthetic Kraken wire-format fixtures. No live coverage claims."""
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock, patch
import sqlite3
import json
import perp_engine as pe
from perp_universe import catalogue, screen

T = 1800000000


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def instrument(m, **changes):
    row = dict(symbol=m, quote="USD", type="flexible_futures", tickSize=.01,
               contractSize=1, tradeable=True, maxPositionSize=1000000,
               openingDate="2022-01-01T00:00:00.000Z",
               marginLevels=[dict(numNonContractUnits=0, initialMargin=.02,
                                  maintenanceMargin=.01)],
               contractValueTradePrecision=4, postOnly=False, category="Layer 1",
               tags=[], tradfi=False, mtf=False, isExpired=False)
    return {**row, **changes}


def ticker(m, **changes):
    row = dict(symbol=m, tag="perpetual", bid=99.99, ask=100.01, bidSize=100,
               askSize=100, volumeQuote=150000., openInterest=120, markPrice=100,
               indexPrice=100, fundingRate=.001, lastTime=iso(T), postOnly=False,
               suspended=False)
    return {**row, **changes}


def payload(t=T, **rows):
    return dict(result="success", serverTime=iso(t), **rows)


def history():
    return [pe.Bar(T-i*3600, 100, 102, 98, 100, 10) for i in range(72, 0, -1)]


class Universe(TestCase):
    def test_spec_guard_and_retail_margin_floor(self):
        row = instrument("PF_XBTUSD", contractValueTradePrecision=-1,
                         retailMarginLevels=[dict(numNonContractUnits=0, initialMargin=.1,
                                                  maintenanceMargin=.05)])
        a = instrument("PF_ALTUSD")
        del a["tradfi"]
        specs, errors = catalogue(payload(instruments=[
            row, a, instrument("PF_NONUSD", tradfi=True), instrument("PF_BADUSD", marginLevels=[]),
            instrument("PF_ABUSD", suspended=True), instrument("PF_XUSD", category="Equities"),
            instrument("PF_POSTUSD", postOnly=True), instrument("PI_XBTUSD"),
            instrument("FF_XBTUSD_221211")]), T)
        self.assertEqual(len(errors), 5)
        self.assertEqual(set(specs), {"PF_XBTUSD", "PF_ALTUSD"})
        self.assertEqual(specs["PF_XBTUSD"]["tiers"], [(0, .1, .05)])
        self.assertEqual(specs["PF_XBTUSD"]["precision"], -1)

    def test_dynamic_refresh_rank_and_candle_staging(self):
        symbols = ["PF_COIN%dUSD" % i for i in range(50)]
        rows = [ticker(m, volumeQuote=200000+i*10000) for i, m in enumerate(symbols)]
        rows[0]["lastTime"] = iso(T-100)
        rows[1]["bid"] = 80
        rows[2]["bidSize"] = .1
        rows[3]["volumeQuote"] = 123
        rows[4]["postOnly"] = True
        engine = Mock()
        engine.db.execute.return_value = []
        engine.ticker_at = 0
        engine.worker.drain.return_value = ({}, {})
        engine.step.side_effect = lambda t,b,h,f,s,r: list(s)
        bars, specs, fx = {}, {}, dict(value=1.2, at=pe.time.monotonic())
        with patch("perp_engine.get", side_effect=[
            payload(instruments=list(map(instrument, symbols))),
            payload(tickers=rows),
            payload(T+5, tickers=rows),
            payload(T+10, instruments=list(map(instrument, symbols[1:]+["PF_NEWUSD"]))),
            payload(T+10, tickers=rows+[ticker("PF_NEWUSD")]),
            ValueError("catalogue down"), payload(T+11, tickers=rows)
        ]), patch("perp_engine.time.time", return_value=T) as clock:
            self.assertEqual(pe.cycle(engine, bars, specs, True, fx), [])
            self.assertEqual(engine.coverage["discovered"], 50)
            self.assertEqual(engine.coverage["monitored"], 48)
            jobs = engine.worker.submit.call_args.args[0]
            self.assertEqual(len(jobs), 45)
            self.assertEqual(jobs[0], ("candles", symbols[-1]))
            engine.worker.drain.return_value = ({k:history() for k in jobs}, {})
            clock.return_value += 5
            self.assertEqual(pe.cycle(engine, bars, specs, False, fx), symbols[:4:-1])
            self.assertEqual(engine.coverage["eligible"], 45)
            self.assertEqual(len(engine.coverage["excluded"]), 5)
            clock.return_value += 5
            pe.cycle(engine, bars, specs, True, fx)
            self.assertNotIn(symbols[0], specs)
            self.assertIn("PF_NEWUSD", engine.coverage["excluded"])
            clock.return_value += 1
            self.assertEqual(pe.cycle(engine, bars, specs, True, fx), [])
            self.assertIn("catalogue", engine.coverage["feed_errors"])
            self.assertIn(symbols[9], engine.step.call_args.args[1])  # exits can still quote

    def test_fail_closed_and_deduplicate(self):
        m = "PF_OTHERUSD"
        for row in [ticker(m, bid=float("nan")), ticker(m, ask=1), ticker(m, tag="month"),
                    ticker(m, lastTime=iso(T+5)), ticker(m, markPrice=0)]:
            self.assertFalse(pe.quotes(payload(tickers=[row]), T))
        self.assertFalse(pe.quotes(payload(tickers=[ticker(m)]*2), T))
        with self.assertRaises(ValueError):
            pe.quotes(payload(tickers=[ticker(m)]), T+30)
        h = [pe.Bar(b.t,100,100,100,100,0) for b in history()]
        book = pe.quotes(payload(tickers=[ticker(m)]), T)
        self.assertIn("volatility", screen({m:{}}, {}, book, {m:h}, T)[2]["excluded"][m])

    def test_only_recover_missing_open_funding(self):
        engine = Mock()
        engine.db = sqlite3.connect(":memory:")
        self.addCleanup(engine.db.close)
        engine.db.executescript("CREATE TABLE accounts(market,position); CREATE TABLE funding(market,hour)")
        engine.db.execute("INSERT INTO accounts VALUES (?,?)", ("PF_XUSD", json.dumps({"opened":T-3600})))
        self.assertEqual(list(pe.missing_rates(engine, T)), [("PF_XUSD", T-3600, T)])
        engine.db.execute("INSERT INTO funding VALUES (?,?)", ("PF_XUSD", T-3600))
        self.assertFalse(list(pe.missing_rates(engine, T)))
