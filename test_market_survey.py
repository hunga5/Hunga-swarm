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

if __name__=="__main__":
    unittest.main()
