import sqlite3
from tempfile import TemporaryDirectory
import unittest
from datetime import datetime, timezone
from perp_news import IncidentMonitor, NoRedirect, incidents
from perp_engine import Quote


class NewsTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.monitor = IncidentMonitor(root.name)
        self.ts = 1800000000
        self.row = dict(id="test123", name="Ethereum (ETH) funding delay",
                        updated_at=datetime.fromtimestamp(self.ts, timezone.utc).isoformat(),
                        status="identified")
        self.data = dict(page={"url":"https://status.kraken.com"}, incidents=[self.row])

    def test_validation(self):
        self.assertIsNone(NoRedirect().redirect_request())
        self.assertEqual([], list(incidents(self.data,self.ts-1)))
        self.assertEqual([], list(incidents(self.data,self.ts+3601)))
        for change in [dict(name="<script>"),dict(updated_at="bad"),dict(status="fake")]:
            self.assertEqual([],list(incidents(dict(self.data,incidents=[dict(self.row,**change)]),self.ts)))
        with self.assertRaises(ValueError):
            list(incidents(dict(self.data,page={"url":"https://status.kraken.com.bad"}),self.ts))

    def test_restart_dedup_and_age(self):
        self.monitor.refresh(self.data,self.ts)
        m = IncidentMonitor(self.monitor.path.parent)
        m.refresh(self.data,self.ts+1)
        r = m.report(self.ts+2)
        self.assertEqual(len(r["public_events"]),1)
        self.assertEqual(r["public_events"][0]["received_at"],self.ts)
        self.assertIsNone(r["heartbeat"])
        self.assertEqual(r["status"],"Unavailable")
        self.assertEqual(m.report(self.ts+3601)["public_events"],[])
        self.assertTrue(m.report(self.ts+3601)["public_error"])

    def test_chronological_marks(self):
        def mark(offset, price):
            t = self.ts+offset
            self.monitor.observe(t,{"PF_ETHUSD": Quote(price-1,price+1,10,10,0,t)})
        mark(-30,100)
        self.monitor.refresh(self.data,self.ts+10)
        mark(5,95)
        mark(20,90)
        mark(30,80)
        with sqlite3.connect(self.monitor.path) as db:
            self.assertEqual(db.execute("SELECT before_mid,mid FROM reaction").fetchall(),[(100,90)])
