import tempfile,unittest
from pathlib import Path
from wide_markets import normalize,Router,portable,COOLDOWN
from strategies import REGISTRY,ALL_BY_ID,MARKETS
from cloud_engine import Engine
from test_swarm import snapshot,q

def row(symbol,t,mid=100.,depth=10000,ident=None):
    return dict(id=ident or symbol,symbol=symbol,venue_status="online",scan_state="quote observed",
        observed_at=t,bid=mid*.9999,ask=mid*1.0001,bid_size=depth,ask_size=depth)

def report(t,rows):
    return {"observed_at":t,"error":"","pairs":rows}

class WideTests(unittest.TestCase):
    def test_fx_and_alias_and_stale(self):
        r=report(100,[row("GBP/USD",100,1.25),row("EUR/GBP",100,.85),
          row("DOGE/USD",100,.2),row("DOGE/GBP",100,.15),
          row("AVAX/EUR",100,10),row("LINK/USD",100,20),row("AAA/USDT",100,1),
          row("XBT/GBP",100,100),row("BTC/USD",100,125)])
        rows,s=normalize(r,100)
        self.assertEqual(s["eligible_pairs"],4)
        self.assertIn("Kraken:DOGE/GBP",rows);self.assertNotIn("Kraken:DOGE/USD",rows)
        self.assertIn("Kraken:LINK/USD",rows);self.assertNotIn("Kraken:BTC/USD",rows)
        x=rows["Kraken:LINK/USD"]
        self.assertAlmostEqual(x["quote"].bid,19.998/(1.25*1.0001))
        self.assertEqual(x["fee_rate"],.008)
        rows,_=normalize(r,100,{"Kraken:DOGE/USD"})
        self.assertTrue(rows["Kraken:DOGE/USD"]["exit_only"])
        self.assertEqual(normalize(r,176)[0],{})
        self.assertEqual(normalize(report(100,[row("LINK/USD",100)]),100)[0],{})
    def test_more_than_six_pairs_and_fills_and_no_duplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            e=Engine(folder,"synthetic_test",expanded=True)
            names=["DOGE","AVAX","LINK","LTC","ATOM","UNI","AAVE","ALGO","NEAR","MANA","SAND","ETC"]
            for i in range(8):
                t=100+i*30;v=100*(1+.001*i)
                rows=[row(n+"/GBP",t,v) for n in names]
                r=e.process(t,snapshot(),broad_report=report(t,rows))
            m=r["market_expansion"]
            self.assertEqual(m["portable_funded"],201)
            self.assertEqual(m["eligible_pairs"],12)
            self.assertEqual(m["distinct_evaluated_assets"],12)
            self.assertGreater(m["evaluated_pairs"],6)
            self.assertGreater(sum(x["entries"] for x in m["activity"]),0)
            pending=[a for a in e.agents if a.pending_at or a.qty]
            keys=[(ALL_BY_ID[a.family].base_id or a.family,a.market_symbol) for a in pending]
            self.assertEqual(len(keys),len(set(keys)))
            self.assertGreater(r["closed_trades"],0)
            f=[x for x in r["recent_trades"] if x["market"] in [n+"/GBP" for n in names]]
            self.assertTrue(f)
            for x in f:self.assertAlmostEqual(x["net"],x["quantity"]*(x["exit"]-x["entry"])-x["fees"])
            self.assertGreater(e.db.execute("select count(*) from wide_fill_context").fetchone()[0],0)
            before=e.router.last
            old=sum(a.evaluated for a in e.agents if portable(ALL_BY_ID[a.family]))
            e.process(t+1,snapshot(),broad_report=report(t,rows))
            self.assertEqual(sum(a.evaluated for a in e.agents if portable(ALL_BY_ID[a.family])),old)
            self.assertEqual(e.router.last,before)
            e.db.close()
    def test_missing_feed_no_fabricated_exit_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            e=Engine(folder,"synthetic_test",expanded=True)
            for i in range(5):
                t=100+i*30
                e.process(t,snapshot(),broad_report=report(t,[row("DOGE/GBP",t,100+i*.2)]))
            open_agents=[a for a in e.agents if a.qty and portable(ALL_BY_ID[a.family])]
            self.assertTrue(open_agents);a=open_agents[0];slot=a.id;qty=a.qty;cash=a.cash;mark=a.last_mark_bid
            r=e.process(t+30,snapshot(),broad_report=report(t+30,[]))
            self.assertEqual(e.agents[slot].qty,qty);self.assertEqual(e.agents[slot].cash,cash)
            self.assertEqual(e.agents[slot].last_mark_bid,mark);self.assertTrue(e.agents[slot].valuation_stale)
            e.db.close();e=Engine(folder,"synthetic_test",expanded=True)
            self.assertEqual(e.agents[slot].qty,qty);self.assertEqual(e.agents[slot].market_symbol,"DOGE/GBP")
            e.db.close()
    def test_v4_and_dev3_ledgers_not_touched(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("hypotheses.sqlite","hypotheses-v5.sqlite"):
                (Path(folder)/name).write_bytes(b"untouched")
            e=Engine(folder,expanded=True)
            self.assertTrue((Path(folder)/"hypotheses-v5-wide.sqlite").exists())
            for name in ("hypotheses.sqlite","hypotheses-v5.sqlite"):
                self.assertEqual((Path(folder)/name).read_bytes(),b"untouched")
            e.db.close()

if __name__=="__main__":unittest.main()
