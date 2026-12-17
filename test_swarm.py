import json, math, tempfile, threading, unittest, urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from strategies import *
from cloud_engine import Engine, Agent, CAPACITY, FEE, SLIP, parse_quotes, parse_trades, TradeFeed
import dashboard

def q(mid=100.,spread=.0004,b=10.,a=10.):
    return Quote(mid*(1-spread/2),mid*(1+spread/2),b,a)

def H(btc=None,eth=None,new=None,previous=None,**kwargs):
    h={m:[q()]*40 for m in MARKETS}
    h.update({BTC:btc or h[BTC],ETH:eth or h[ETH],"trade_new":new or [],"trade_previous":previous or []})
    for key,values in kwargs.items():h[globals()[key]]=values
    return h

def snapshot(btc=None,eth=None):
    d={m:q() for m in MARKETS}
    if btc is not None:d[BTC]=btc
    if eth is not None:d[ETH]=eth
    return d

def cross_fixture(overrides):
    h=H()
    for m,prices in overrides.items():h[m]=[q(x) for x in prices]
    return h

def print_trade(i,price=100,size=.001,side="b",timestamp=100):
    return Trade(i,timestamp,price,size,side)

class StrategyTests(unittest.TestCase):
    def test_each_distinct_trigger_and_neutral(self):
        cases={
            "quote-drift":H(btc=[q(x) for x in [100,100.05,100.1,100.2]]),
            "sell-exhaustion":H(eth=[q(x) for x in [100,99.6,99.5,99.6]]),
            "range-break":H(btc=[q()]*20+[q(100.2)]),
            "failed-down-break":H(eth=[q()]*20+[q(99.8),q(100.04)]),
            "queue-imbalance":H(btc=[q(b=10,a=1)]*3),
            "ask-queue-depletion":H(eth=[q(b=10,a=10),q(b=10,a=1)]),
            "spread-shock-recovery":H(btc=[q()]*10+[q(99.7,.003),q(99.8)]),
            "btc-leads-eth":H(btc=[q(),q(),q(),q(100.3)],eth=[q()]*4),
            "eth-relative-reversion":H(btc=[q()]*31,eth=[q()]*29+[q(99.4),q(99.5)]),
            "bid-led-reprice":H(btc=[Quote(99.9,100.1,10,10),Quote(100.02,100.1,10,10)]),
            "usd-buy-flow":H(new=[print_trade(i,100+i*.01) for i in range(4)]),
            "usd-block-follow":H(previous=[print_trade(i) for i in range(12)],new=[print_trade(12,100,.02)]),
            "usd-sell-absorption":H(previous=[print_trade(i,100,.001,"s") for i in range(5)],new=[print_trade(5,100.01),print_trade(6,100.03,.001,"s"),print_trade(7,100.04)]),
            "broad-market-thrust":cross_fixture({m:[100,100,100,100.1] for m in MARKETS if m!=SOL}),
            "cross-sectional-rotation":cross_fixture({XRP:[100,100,100,99.8,99.8,99.8,100.1]}),
            "dispersion-convergence":cross_fixture({ADA:[100,99.9,99.8,99.5,99.5,99.5,99.6]}),
            "defensive-relative-strength":cross_fixture({m:[100,100,100,100,100.05 if m==DOT else 99.9] for m in MARKETS}),
            "execution-vwap-reclaim":H(previous=[print_trade(i,101) for i in range(9)]+[print_trade(9,99)],new=[print_trade(10,99),print_trade(11,102)]),
            "small-buy-barrage":H(new=[print_trade(i,100+i*.01,.001,"b") for i in range(4)]+[print_trade(4,100.05,.03,"s")]),
            "two-sided-price-acceptance":H(previous=[print_trade(i,100,.001,"b" if i%2 else "s") for i in range(5)],new=[print_trade(5,100.1)]),
            "bid-liquidity-refill":H(eth=[q(b=10,a=10),q(b=3,a=10),q(b=15,a=9)]),
        }
        self.assertEqual(set(cases),{s.id for s in BASE_REGISTRY})
        self.assertEqual(len(REGISTRY),len({s.signal for s in REGISTRY}))
        signatures=set()
        for s in BASE_REGISTRY:
            with self.subTest(strategy=s.id):
                self.assertTrue(s.signal(cases[s.id],s.market))
                self.assertFalse(s.signal(H(),s.market))
                self.assertFalse(s.signal({m:[q()] for m in MARKETS},s.market))
                sig=tuple(bool(s.signal(case,s.market)) for case in cases.values())
                self.assertNotIn(sig,signatures,"Fixtures show duplicate behavior")
                signatures.add(sig)

    def test_parse_kraken_and_reject_invalid(self):
        row={"b":["99","1","2.5"],"a":["100","1","3.5"]}
        raw={"error":[],"result":{k:row for k in ("XXBTZGBP","XETHZGBP","SOLGBP","XRPGBP","ADAGBP","DOTGBP")}}
        self.assertEqual(parse_quotes(raw)[BTC],Quote(99,100,2.5,3.5))
        for bad in ({"error":["bad"]}, {"error":[],"result":{"XXBTZGBP":row}},
                    {"error":[],"result":{"XXBTZGBP":{"a":["nan","1","1"],"b":["99","1","1"]},"XETHZGBP":row}}):
            with self.assertRaises(ValueError):parse_quotes(bad)

class AccountingTests(unittest.TestCase):
    def test_entry_exit_costs_and_size(self):
        s=BY_ID["quote-drift"]
        a=Agent(0,s.id);h=H(btc=[q(x) for x in [100,100.05,100.1,100.2]])
        self.assertIsNone(a.step(100,h,h[BTC][-1]))
        self.assertEqual(a.pending_at,100);self.assertEqual(a.qty,0)
        a.step(101,h,q(100.2,a=.00001));self.assertEqual(a.qty,0)
        a.step(102,h,h[BTC][-1]);a.step(103,h,q(100.25))
        self.assertGreater(a.qty,0);self.assertGreater(a.cash,0)
        self.assertLess(a.cash,500);self.assertEqual(a.signal_at,102)
        self.assertLess(a.equity(q(100.25)),500)
        self.assertIsNone(a.step(103+s.hold_seconds,h,q(102)))
        self.assertGreater(a.exit_pending_at,0)
        self.assertIsNone(a.step(104+s.hold_seconds,h,q(102,b=.00001)))
        f=a.step(105+s.hold_seconds,h,q(102))
        self.assertEqual(a.qty,0);self.assertEqual(a.trades,1)
        self.assertAlmostEqual(a.cash-500,f[9]);self.assertAlmostEqual(a.fees,f[10])

    def test_stale_signal_does_not_fill(self):
        a=Agent(0,"quote-drift",pending_at=10)
        a.step(40,H(),q());self.assertEqual(a.qty,0);self.assertEqual(a.pending_at,0)

    def test_cohort_restart_report_and_gap(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test")
            for t,x in enumerate([100,100.05,100.1,100.2,100.25],100):
                r=e.process(t,snapshot(q(x)))
            self.assertEqual(r["implemented_strategies"],len(REGISTRY))
            self.assertEqual(r["reserved_agents"],CAPACITY-len(REGISTRY))
            self.assertEqual(len(r["leaderboard"]),CAPACITY)
            self.assertEqual(r["forward_active_agents"],0)
            self.assertEqual(r["main_equity"],500)
            self.assertGreater(r["open_positions"],0)
            self.assertLess(r["research_equity"],CAPACITY*500)
            old_epoch=e.epoch;old_equity=r["research_equity"];e.db.close()
            e=Engine(p,"synthetic_test")
            self.assertEqual(e.epoch,old_epoch)
            self.assertIsNone(e.process(104,snapshot()))
            r=e.process(200,snapshot(q(100.25)))
            self.assertAlmostEqual(r["research_equity"],old_equity)
            r=e.process(201,snapshot(q(100.25)))
            self.assertGreater(r["closed_trades"],0)
            self.assertIn("quote-drift",{f["strategy"] for f in r["recent_trades"]})
            e.process(400,snapshot(q(100.25)))
            r=e.process(401,snapshot(q(100.25)))
            self.assertEqual(r["open_positions"],0)
            self.assertFalse((Path(p)/"forward-report.json").exists())
            e.db.close()

    def test_failed_transaction_rollback(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test");e.process(100,snapshot())
            e.db.execute("create trigger fail_history before insert on history begin select raise(abort,'test failure');end;")
            before=[a.evaluated for a in e.agents]
            with self.assertRaises(Exception):e.process(101,snapshot())
            self.assertEqual(e.last,100)
            self.assertEqual([a.evaluated for a in e.agents],before)
            self.assertEqual(e.db.execute("select count(*) from history").fetchone()[0],1)
            e.db.close()

class TradeFlowTests(unittest.TestCase):
    def test_trade_parse_and_dedup_forward_entries(self):
        cursor,rows=parse_trades({"error":[],"result":{"XXBTZUSD":[["100",".01",100,"b","m","",1]],"last":"1001"}})
        self.assertEqual(cursor,"1001");self.assertEqual(rows,[Trade(1,100,100,.01,"b")])
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test")
            trades=[print_trade(i,100+i*.02,.002,timestamp=100) for i in range(4)]
            r=e.process(100,snapshot(),trades)
            self.assertEqual(r["forward_trade_prints"],4)
            self.assertGreaterEqual(r["signals"],1)
            r=e.process(101,snapshot(),trades)
            self.assertEqual(r["forward_trade_prints"],4)
            a=next(x for x in r["leaderboard"] if x["family"]=="usd-buy-flow")
            self.assertEqual(a["entries"],1)
            self.assertEqual(a["signals"],1)
            self.assertEqual(r["forward_active_agents"],0)
            e.db.close()

    def test_trade_feed_discards_first_batch_and_duplicates(self):
        import io,time
        now=time.time()
        def raw(trades,cursor):
            return io.BytesIO(json.dumps({"error":[],"result":{"XXBTZUSD":trades,"last":cursor}}).encode())
        a=["100",".01",now,"b","m","",1];b=["101",".01",now+.1,"b","m","",2]
        f=TradeFeed();f.start=now-1
        with patch("cloud_engine.urllib.request.urlopen",side_effect=[raw([a],"1001"),raw([a,b],"1002"),raw([b],"1002")]):
            self.assertEqual(f.poll(),[])
            f.last_poll=0;self.assertEqual([x.id for x in f.poll()],[2])
            f.last_poll=0;self.assertEqual(f.poll(),[])

    def test_trade_feed_reanchors_stale_cursor_without_replaying_seed(self):
        import io,time
        now=time.time()
        def raw(t,ident,cursor):
            return io.BytesIO(json.dumps({"error":[],"result":{"XXBTZUSD":[
                ["100",".01",t,"b","m","",ident]],"last":cursor}}).encode())
        f=TradeFeed();f.start=now-1000;f.cursor="1000"
        with patch("cloud_engine.urllib.request.urlopen",side_effect=[
                raw(now-700,1,"1001"),raw(now,2,"1002"),raw(now,3,"1003")]) as http:
            self.assertEqual(f.poll(),[])
            self.assertIsNone(f.cursor)
            self.assertEqual(f.error,"stale_trade_feed_reseed")
            self.assertEqual(f.telemetry["stale_reseeds"],1)
            f.last_poll=0;self.assertEqual(f.poll(),[])
            self.assertNotIn("since=",http.call_args.args[0])
            f.last_poll=0;self.assertEqual([x.id for x in f.poll()],[3])
            self.assertEqual(f.samples,1)
            self.assertEqual(f.error,"")


class CompetitionTests(unittest.TestCase):
    def test_all_agents_distinct_boolean_programs(self):
        self.assertEqual(len(REGISTRY),1000)
        self.assertEqual(len(BASE_REGISTRY),21)
        self.assertEqual(len(SHADOW_REGISTRY),256)
        self.assertFalse(set(BY_ID)&{x.id for x in SHADOW_REGISTRY})
        keys=set()
        for s in REGISTRY:
            key=(s.base_id or s.id,tuple(sorted(s.conditions)))
            self.assertNotIn(key,keys);keys.add(key)
            if s.kind!="conditional":continue
            self.assertTrue(s.conditions)
            self.assertEqual(len({c.split(":")[0] for c in s.conditions}),len(s.conditions))
            self.assertFalse(any(c.split(":")[0] in EXCLUDES[s.base_id] for c in s.conditions))
            # Construct a symbolic witness for the Boolean program. Omitting any
            # required predicate disables it; missing parent event disables it.
            h={"research_signals":{x.id:x.id==s.base_id for x in BASE_REGISTRY},
               "research_context":{m:frozenset(s.conditions) for m in MARKETS}}
            self.assertTrue(s.signal(h,s.market))
            for c in s.conditions:
                h["research_context"][s.market]=frozenset(x for x in s.conditions if x!=c)
                self.assertFalse(s.signal(h,s.market))
            h["research_context"][s.market]=frozenset(s.conditions)
            h["research_signals"][s.base_id]=False
            self.assertFalse(s.signal(h,s.market))

    def test_thousand_active_accounts_and_conservation(self):
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test")
            r=e.process(100,snapshot())
            self.assertEqual(r["evaluated_agents"],1000)
            self.assertEqual(r["reserved_agents"],0)
            self.assertEqual(r["base_mechanisms"],21)
            self.assertEqual(r["conditional_challengers"],979)
            self.assertEqual(r["shadow_candidates"],256)
            self.assertEqual(r["research_equity"],500000)
            self.assertEqual(len({a["competition_rank"] for a in r["leaderboard"]}),1000)
            self.assertTrue(all(a["cash"]==500 and a["evaluated"]==1 for a in r["leaderboard"]))
            self.assertEqual(r["competition_evidence_ready"],0)
            e.db.close()

    def test_monthly_holdout_freezes_then_tests_future(self):
        from datetime import datetime,timezone
        def month_ts(month,day):return int(datetime.fromisoformat(f"{month}-{day:02d}T00:00:00+00:00").timestamp())
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test")
            for month in ("2026-10","2026-11"):
                with e.db:
                    e.db.executemany("insert into history values (?,500000)",[(month_ts(month,day),) for day in range(1,21)])
                    for i in range(30):
                        t=month_ts(month,1+i//2)+10+i
                        e.db.execute("insert into fills values (?,?,?,?,?,?,?,?,?,?,?,?)",(0,"quote-drift",BTC,t-2,t-1,t,100,101,.1,.07,.03,"fixture"))
                if month=="2026-10":
                    first=e.monthly_tournament("2026-11")
                    self.assertEqual(first["selected"],[0])
                    self.assertEqual(first["passed_previous_holdout"],[])
            second=e.monthly_tournament("2026-12")
            self.assertEqual(second["passed_previous_holdout"],[0])
            e.db.close()

class EvolutionTests(unittest.TestCase):
    def seed_window(self,e,start,a,p,positive=True):
        # Explicit synthetic database fixtures, not claimed forward fills.
        with e.db:
            for hour in range(2):
                e.db.executemany("insert or ignore into history values (?,500000)",[(start+hour*3600+30+j*3,) for j in range(60)])
                for j in range(10):
                    t=start+hour*3600+300+j*5
                    for table,x,net in (("fills",a,-.2),("probe_fills",p,.2 if positive else -.2)):
                        e.db.execute(f"insert into {table} values (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (x.id,x.family,ALL_BY_ID[x.family].market,t-2,t-1,t,100,100+net+.05,1,net,.05,"synthetic fixture"))
                        x.cash+=net;x.realized+=net;x.trades+=1;x.entries+=1;x.fees+=.05

    def test_two_window_promotion_conserves_slot_and_restarts(self):
        from evolution import WINDOW
        with tempfile.TemporaryDirectory() as root:
            e=Engine(root,"synthetic_test")
            p=e.probes[0]
            a=next(x for x in e.agents if ALL_BY_ID[x.family].kind=="conditional" and ALL_BY_ID[x.family].base_id==ALL_BY_ID[p.family].base_id)
            slot=a.id;old=a.family;challenger=p.family;start=WINDOW*500
            self.seed_window(e,start,a,p)
            r=e.process(start+WINDOW,snapshot())
            self.assertEqual(r["evolution"]["total_promotions"],0)
            self.assertEqual(r["evolution"]["nominations"][0]["candidate"],challenger)
            self.assertEqual(r["evolution"]["nominations"][0]["slot"],slot)
            self.assertEqual(r["evolution"]["nominations"][0]["incumbent"],old)
            a=e.agents[slot];p=next(x for x in e.probes if x.family==challenger)
            self.seed_window(e,start+WINDOW,a,p)
            old_cash=a.cash;old_realized=a.realized;old_trades=a.trades
            # Roll back the whole transaction, including a proposed promotion.
            e.db.execute("create trigger fail_promotion before insert on agents begin select raise(abort,'fixture');end;")
            with self.assertRaises(Exception):e.process(start+2*WINDOW,snapshot())
            self.assertEqual(e.agents[slot].family,old)
            self.assertEqual(e.db.execute("select count(*) from evolution_promotions").fetchone()[0],0)
            e.db.execute("drop trigger fail_promotion")
            r=e.process(start+2*WINDOW,snapshot())
            a=e.agents[slot]
            self.assertEqual(r["evolution"]["total_promotions"],1)
            self.assertEqual(a.family,challenger);self.assertEqual(a.generation,1)
            self.assertAlmostEqual(a.cash,old_cash);self.assertAlmostEqual(a.realized,old_realized)
            self.assertEqual(a.trades,old_trades)
            row=r["leaderboard"][slot]
            self.assertEqual(row["current_trades"],0);self.assertEqual(row["current_realized"],0)
            self.assertEqual(row["holdout_status"],"research")
            self.assertEqual(len(e.probes),256);self.assertNotIn(challenger,{x.family for x in e.probes})
            self.assertEqual(len({x.family for x in e.agents+e.probes}),1256)
            self.assertEqual(e.db.execute("select count(*) from fills where agent=? and strategy=?",(slot,old)).fetchone()[0],40)
            self.assertEqual(e.db.execute("select count(*) from probe_fills where strategy=?",(challenger,)).fetchone()[0],40)
            epoch=e.epoch;e.db.close()
            e=Engine(root,"synthetic_test")
            self.assertEqual(e.epoch,epoch);self.assertEqual(e.agents[slot].family,challenger)
            self.assertEqual(e.agents[slot].generation,1);self.assertEqual(len(e.probes),256)
            self.assertEqual(e.process(start+2*WINDOW+1,snapshot())["evolution"]["total_promotions"],1)
            e.db.close()

    def test_reject_loss_open_position_or_missing_holdout_coverage(self):
        from evolution import WINDOW
        for failure in ("loss","open","coverage"):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as root:
                e=Engine(root,"synthetic_test")
                p=e.probes[0];a=next(x for x in e.agents if ALL_BY_ID[x.family].kind=="conditional" and ALL_BY_ID[x.family].base_id==ALL_BY_ID[p.family].base_id)
                slot=a.id;old=a.family;challenger=p.family;start=WINDOW*500
                self.seed_window(e,start,a,p)
                self.assertTrue(e.process(start+WINDOW,snapshot())["evolution"]["nominations"])
                a=e.agents[slot];p=next(x for x in e.probes if x.family==challenger)
                if failure!="coverage":self.seed_window(e,start+WINDOW,a,p,positive=failure!="loss")
                if failure=="open":
                    a.qty=.1;a.entry=100.;a.entry_mid=100.;a.opened=start+2*WINDOW-1;a.cash-=10
                r=e.process(start+2*WINDOW,snapshot())
                self.assertEqual(r["evolution"]["total_promotions"],0)
                self.assertEqual(e.agents[slot].family,old)
                self.assertTrue(r["evolution"]["dismissed"])
                e.db.close()

    def test_late_nomination_cannot_use_earlier_holdout_trades(self):
        from evolution import WINDOW
        with tempfile.TemporaryDirectory() as root:
            e=Engine(root,"synthetic_test")
            p=e.probes[0];a=next(x for x in e.agents if ALL_BY_ID[x.family].kind=="conditional" and ALL_BY_ID[x.family].base_id==ALL_BY_ID[p.family].base_id)
            slot=a.id;old=a.family;candidate=p.family;start=WINDOW*500
            self.seed_window(e,start,a,p)
            # First review is late in the confirmation window.
            self.assertTrue(e.process(start+WINDOW+7200,snapshot())["evolution"]["nominations"])
            a=e.agents[slot];p=next(x for x in e.probes if x.family==candidate)
            self.seed_window(e,start+WINDOW,a,p)
            r=e.process(start+2*WINDOW,snapshot())
            self.assertEqual(r["evolution"]["total_promotions"],0)
            self.assertEqual(e.agents[slot].family,old);e.db.close()

class HttpTests(unittest.TestCase):
    def test_routes(self):
        with tempfile.TemporaryDirectory() as p:
            root=Path(p);(root/"dashboard.html").write_text("HUNGA SWARM")
            (root/"forward-report.json").write_text('{"mode":"public_quote_forward_paper","market_timestamp":100}')
            with patch.object(dashboard,"ROOT",root):
                server=ThreadingHTTPServer(("127.0.0.1",0),dashboard.Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                url=f"http://127.0.0.1:{server.server_port}"
                try:
                    for method,path in [("GET","/"),("GET","/?view=research"),("HEAD","/?view=research"),("GET","/api/report?x=1")]:
                        with urllib.request.urlopen(urllib.request.Request(url+path,method=method)) as f:
                            self.assertEqual(f.status,200)
                            if method=="HEAD":self.assertEqual(f.read(),b"")
                            elif path.startswith("/api"):self.assertEqual(json.load(f)["market_timestamp"],100)
                            else:self.assertIn(b"HUNGA SWARM",f.read())
                    import gzip
                    with urllib.request.urlopen(urllib.request.Request(url+"/api/report",headers={"Accept-Encoding":"gzip"})) as f:
                        self.assertEqual(f.headers.get("Content-Encoding"),"gzip")
                        self.assertEqual(json.loads(gzip.decompress(f.read()))["market_timestamp"],100)
                finally:server.shutdown();server.server_close();thread.join()
if __name__=="__main__": unittest.main()
