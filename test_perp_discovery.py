import tempfile
import unittest
from perp_engine import Research, discover_specs, quotes, timestamp

class Discovery(unittest.TestCase):
    def test_supported_contracts_only(self):
        base=dict(tradeable=True,type="flexible_futures",contractSize=1,quote="USD",contractValueTradePrecision=3)
        rows=[dict(base,symbol="PF_NEWUSD"),dict(base,symbol="FF_NEWUSD_123"),dict(base,symbol="PF_BADUSD",tradeable=False),dict(base,symbol="PF_INVERSEUSD",contractSize=10)]
        self.assertEqual(discover_specs(dict(result="success",instruments=rows)),{"PF_NEWUSD":3})
        with self.assertRaises(ValueError):
            discover_specs(dict(result="error",instruments=[]))

    def test_new_market_accounts_and_restart(self):
        with tempfile.TemporaryDirectory() as d:
            engine=Research(d)
            engine.ensure_accounts({"PF_NEWUSD":3})
            self.assertEqual(engine.db.execute("SELECT count(*) FROM accounts").fetchone()[0],5)
            engine.db.close()
            engine=Research(d)
            engine.ensure_accounts({"PF_NEWUSD":3})
            self.assertEqual(engine.db.execute("SELECT count(*) FROM accounts").fetchone()[0],5)
            engine.db.close()

    def test_quote_coverage_is_not_listing_coverage(self):
        t="2026-12-17T07:00:00Z"
        row=dict(symbol="PF_NEWUSD",tag="perpetual",suspended=False,bid=10,ask=11,bidSize=5,askSize=5,fundingRate=0,lastTime=t)
        payload=dict(result="success",serverTime=t,tickers=[row,dict(row,symbol="PF_OTHERUSD",postOnly=True)])
        self.assertEqual(set(quotes(payload,timestamp(t),{"PF_NEWUSD","PF_OTHERUSD"})),{"PF_NEWUSD"})
        with self.assertRaises(ValueError):
            quotes(payload,timestamp(t)+91,{"PF_NEWUSD"})
