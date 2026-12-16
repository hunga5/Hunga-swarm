import tempfile
import unittest
from market_survey import build_report, Survey, CATALOG_URL, TICKER_URL

CATALOG={"XXBTZGBP":{"base":"XXBT","quote":"ZGBP","wsname":"XBT/GBP","status":"online"},
         "XRPGBP":{"base":"XRP","quote":"ZGBP","wsname":"XRP/GBP","status":"online"},
         "DOWNEUR":{"base":"DOWN","quote":"ZEUR","status":"cancel_only"},
         "MISSINGUSD":{"base":"MISSING","quote":"ZUSD","status":"online"}}

def ticker(bid,ask):
    return {"b":[str(bid)],"a":[str(ask)]}

class MarketSurveyTests(unittest.TestCase):
    def test_coverage_is_not_inflated_by_invalid_or_missing_quotes(self):
        report=build_report(CATALOG,{"XXBTZGBP":ticker(99,100),"XRPGBP":ticker(.59,.58),"DOWNEUR":ticker(1,2),"EXTRA":ticker(1,2)},100)
        self.assertEqual(report["discovered_pairs"],4)
        self.assertEqual(report["observed_pairs"],2)
        self.assertEqual(report["online_pairs"],3)
        self.assertEqual(report["observed_online_pairs"],1)
        self.assertEqual(report["unmatched_ticker_count"],1)
        self.assertEqual({x["id"]:x["scan_state"] for x in report["pairs"]}["XRPGBP"],"invalid ticker")
        self.assertEqual({x["id"]:x["scan_state"] for x in report["pairs"]}["MISSINGUSD"],"missing ticker")

    def test_receipt_based_changes_and_gap(self):
        old=build_report(CATALOG,{"XRPGBP":ticker(1,1)},100)
        r=build_report(CATALOG,{"XRPGBP":ticker(1.1,1.1)},130,old)
        self.assertAlmostEqual(next(x for x in r["pairs"] if x["id"]=="XRPGBP")["change_pct"],10)
        after_gap=build_report(CATALOG,{"XRPGBP":ticker(1.1,1.1)},200,old)
        self.assertIsNone(next(x for x in after_gap["pairs"] if x["id"]=="XRPGBP")["change_pct"])

    def test_survey_fetches_all_tickers_and_reports_failure(self):
        calls=[]
        def fetch(url):
            calls.append(url)
            if url==CATALOG_URL:return CATALOG
            if calls.count(TICKER_URL)>1:raise ValueError("failure")
            return {"XRPGBP":ticker(.58,.581)}
        with tempfile.TemporaryDirectory() as p:
            survey=Survey(p,fetch,clock=lambda:100)
            a=survey.cycle()
            self.assertEqual(a["observed_pairs"],1)
            self.assertEqual(calls,[CATALOG_URL,TICKER_URL])
            b=survey.cycle()
            self.assertEqual(b["discovered_pairs"],4)
            self.assertEqual(b["observed_pairs"],0)
            self.assertEqual(b["error"],"ValueError")
            self.assertEqual(calls,[CATALOG_URL,TICKER_URL,TICKER_URL])

class ApiTests(unittest.TestCase):
    def test_separate_read_only_reports(self):
        import json
        import threading
        import urllib.request
        from pathlib import Path
        from http.server import ThreadingHTTPServer
        from unittest.mock import patch
        import dashboard
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"market-coverage-report.json").write_text('{"discovered_pairs":4}')
            (root/"market-research-report.json").write_text('{"qualified_candidates":0}')
            with patch.object(dashboard,"ROOT",root):
                server=ThreadingHTTPServer(("127.0.0.1",0),dashboard.Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    base=f"http://127.0.0.1:{server.server_port}"
                    for path,key,value in [("/api/coverage","discovered_pairs",4),("/api/research","qualified_candidates",0)]:
                        with urllib.request.urlopen(base+path) as f:
                            self.assertEqual(json.load(f)[key],value)
                    with urllib.request.urlopen(base+"/api/report") as f:
                        self.assertIsNone(json.load(f))
                finally:
                    server.shutdown();server.server_close();thread.join()

if __name__=="__main__":
    unittest.main()
