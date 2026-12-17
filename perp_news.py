"""Read-only incident research. No account access, strategy calls or order paths.

Kraken Status is first-party evidence of service problems only. It cannot prove
surprise or a price impact. Timestamped marks are diagnostics, never paper fills.
J7 is deliberately disconnected pending verified dedicated-session provisioning.
"""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.request import build_opener, HTTPRedirectHandler

URL = "https://status.kraken.com/api/v2/incidents.json"
MAX_AGE = 3600
POLL = 90


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch():
    with build_opener(NoRedirect()).open(URL, timeout=10) as response:
        if response.geturl() != URL or response.status != 200:
            raise ValueError("unexpected status feed origin")
        body = response.read(2_000_001)
        if len(body) > 2_000_000:
            raise ValueError("status feed too large")
        return json.loads(body)


def incidents(payload, now):
    if payload["page"]["url"].rstrip("/") != "https://status.kraken.com":
        raise ValueError("wrong status page")
    rows = payload["incidents"]
    if not isinstance(rows, list):
        raise ValueError("missing incidents")
    for row in rows:
        try:
            key = row["id"]
            if not re.fullmatch("[a-z0-9]{6,40}", key):
                continue
            dt = datetime.fromisoformat(row["updated_at"].replace("Z", "+00:00"))
            if dt.tzinfo is None or not 0 <= now - dt.timestamp() <= MAX_AGE:
                continue
            status = row["status"]
            if status not in ("investigating", "identified", "monitoring", "resolved", "postmortem"):
                continue
            title = " ".join(row["name"].split())[:180]
            if not title or "<" in title or ">" in title:
                continue
            # A ticker in parentheses is a candidate mapping only. No fuzzy
            # matching, headline sentiment, or market-wide extrapolation.
            tickers = sorted(set(re.findall(r"\(([A-Z0-9]{2,12})\)", title)))
            yield dict(id=key, source="Kraken Status", title=title, status=status,
                       ts=dt.timestamp(), received_at=now, tickers=tickers,
                       surprise="unknown", priced_in="unknown")
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            continue


class IncidentMonitor:
    def __init__(self, root):
        self.path = Path(root) / "perp-incidents.sqlite"
        self.heartbeat = None
        self.error = ""
        self.events = []
        self.before = {}
        self.stop = threading.Event()

    def refresh(self, payload, now):
        rows = list(incidents(payload, now))
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS incidents(
                id TEXT, ts REAL, data TEXT, PRIMARY KEY(id,ts))""")
            for event in rows:
                db.execute("INSERT OR IGNORE INTO incidents VALUES (?,?,?)",
                           (event["id"], event["ts"], json.dumps(event)))
            recent = db.execute("""SELECT data FROM incidents
                WHERE ts BETWEEN ? AND ? ORDER BY ts DESC,id LIMIT 25""",
                                (now-MAX_AGE, now)).fetchall()
        self.events = [json.loads(x[0]) for x in recent]
        self.heartbeat, self.error = now, ""

    def observe(self, now, book):
        """Record one post-receipt midpoint and compare to a pre-publication mark.

        An older feed item discovered on startup has no honest pre-event mark.
        Never look back into historical candles to fill a missing observation.
        """
        try:
            for event in self.events:
                if not 0 <= now-event["received_at"] <= 60 or now-event["ts"] > MAX_AGE:
                    continue
                for ticker in event["tickers"]:
                    market = "PF_" + ("XBT" if ticker == "BTC" else ticker) + "USD"
                    q = book.get(market)
                    if not q or not q.valid(now) or not event["received_at"] <= q.time <= now:
                        continue
                    previous = self.before.get(market)
                    if not previous or not 0 < event["ts"]-previous[0] <= 300:
                        continue
                    with closing(sqlite3.connect(self.path, timeout=.05)) as db, db:
                        db.execute("""CREATE TABLE IF NOT EXISTS reaction(
                            id TEXT, ts REAL, market TEXT, before_at REAL, before_mid REAL,
                            observed_at REAL, mid REAL, PRIMARY KEY(id,ts,market))""")
                        db.execute("INSERT OR IGNORE INTO reaction VALUES (?,?,?,?,?,?,?)",
                                   (event["id"], event["ts"], market, *previous,
                                    now, (q.ask+q.bid)/2))
            for market,q in book.items():
                old = self.before.get(market)
                if q.valid(now) and q.time <= now and (not old or now-old[0] >= 240):
                    self.before[market] = now, (q.ask+q.bid)/2
        except Exception as exc:
            self.error = "incident observation error: " + type(exc).__name__

    def run(self):
        while not self.stop.is_set():
            try:
                payload = fetch()
                self.refresh(payload, time.time())
            except Exception as exc:
                self.error = "Kraken Status unavailable: " + type(exc).__name__
            self.stop.wait(POLL)

    def report(self, now):
        stale = self.heartbeat is not None and not 0 <= now-self.heartbeat <= 3*POLL
        return dict(status="Unavailable", heartbeat=None, latest=None,
                    error="J7 owner session not configured. No verified live event.",
                    public_heartbeat=self.heartbeat,
                    public_error=self.error or ("Stale status feed" if stale else ""),
                    public_events=[e for e in self.events if e["received_at"] <= now
                                   and 0 <= now-e["ts"] <= MAX_AGE])


def start(root):
    monitor = IncidentMonitor(root)
    threading.Thread(target=monitor.run, daemon=True, name="kraken-status").start()
    return monitor
