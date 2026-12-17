"""Forward integration with invented symbols and prices."""
import json
import tempfile
import unittest
from paper_check import checkpoint
from perp_dislocation import response
from perp_engine import Research, Quote
from test_universe import T, catalogue, payload, instrument, history, screen


class Forward(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.engine = Research(temp.name, "synthetic")
        self.addCleanup(self.engine.db.close)

    def test_wide_decisions_and_restart(self):
        names = [f"PF_TEST{i}USD" for i in range(100)]
        specs, errors = catalogue(payload(instruments=list(map(instrument,names))), T)
        bars = {m:history() for m in names}
        def scan(t, amplitude):
            book = {}
            for i,m in enumerate(names):
                price = 100 + (amplitude if i%2 else -amplitude)
                book[m] = Quote(price-.01,price+.01,100,100,0,t,price,1e6)
            eligible, _, self.engine.coverage = screen(specs,errors,book,bars,t)
            self.engine.coverage.update(ticker_at=t,feed_errors={})
            return self.engine.step(t,book,bars,1.25,eligible,{})
        self.assertEqual(scan(T,0)["positions"],[])
        r = scan(T+5,4)
        self.assertEqual(r["coverage"]["eligible"],100)
        self.assertEqual(r["coverage"]["trading"],100)
        self.assertEqual(checkpoint(r)["thesis_count"],100)
        self.assertLess(checkpoint(r)["unrealized_gbp"],0)
        self.assertEqual({p["direction"] for p in r["positions"]},{"LONG","SHORT"})
        self.assertEqual(len(r["positions"]),100)
        frozen = dict(self.engine.db.execute("SELECT account,thesis FROM decisions_v2"))
        for p in r["positions"]:
            self.assertTrue(p["thesis"])
            self.assertEqual(json.loads(frozen[p["account"]])["evidence"],p["evidence"])
        self.assertEqual(scan(T+10,4)["closed"],0)
        self.engine.db.close()
        self.engine = Research(self.engine.root,"synthetic")
        self.addCleanup(self.engine.db.close)
        with self.assertRaises(ValueError):
            scan(T+10,4)
        self.assertEqual(self.engine.ticker_at,T+10)
        self.engine.coverage={"ticker_at":T+10}
        with self.assertRaisesRegex(ValueError,"duplicate exchange"):
            self.engine.step(T+12,{},{},1,{},{})
        r = scan(T+15,4)
        self.assertEqual(len(r["positions"]),100)
        self.assertEqual(r["main_usd"],500)
        self.assertEqual(r["realized"],0)

    def test_basis_unwind_needs_contiguous_observations(self):
        m="PF_TESTUSD"
        def scan(t,price,oi):
            q=Quote(price-.01,price+.01,100,100,.001,t,price,1e6,oi,100)
            return self.engine.step(t,{m:q},{m:history()},1,{m:3},{})
        scan(T,102,100)
        self.assertFalse(scan(T+600,101,90)["positions"])
        r=scan(T+900,100.6,80)
        self.assertEqual(r["positions"][0]["direction"],"SHORT")
        self.assertEqual(r["positions"][0]["hypothesis"],"basis-unwind")

    def test_leader_needs_later_confirmation(self):
        moves=[.001*(i%7-3) for i in range(38)]+[.009]
        def path(ret):
            x=[100.]
            for r in ret:
                x.append(x[-1]*(1+r))
            return x
        x=path(moves)
        y=path([0]+moves[:-1])
        self.assertEqual(response(x,y)[0],1)
        self.assertIsNone(response(x,x))
        self.assertIsNone(response(x,path([0]+moves[:26]+[-v for v in moves[26:-1]])))
