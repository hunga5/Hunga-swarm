"""Public Kraken spot-pair discovery and market-wide quote surveillance.

This is broad observation, not a market-wide trading engine. Receipt time is
not an exchange event timestamp. No private endpoints, keys or orders.
"""
import json
import math
import time
import urllib.request
from pathlib import Path

CATALOG_URL="https://api.kraken.com/0/public/AssetPairs"
TICKER_URL="https://api.kraken.com/0/public/Ticker"
POLL_SECONDS=30
CATALOG_SECONDS=3600
MAX_CHANGE_GAP=90


def public_result(url):
    with urllib.request.urlopen(url,timeout=15) as response:
        result=json.load(response)
    if result.get("error") or not isinstance(result.get("result"),dict):
        raise ValueError("Kraken public market response error")
    return result["result"]


def finite_positive(x):
    f=float(x)
    if not math.isfinite(f) or f<=0:
        raise ValueError("invalid market price")
    return f


def parse_quote(row):
    bid=finite_positive(row["b"][0])
    ask=finite_positive(row["a"][0])
    if bid>ask:
        raise ValueError("crossed market")
    mid=(bid+ask)/2
    return bid,ask,mid,100*(ask-bid)/mid


def positive_size(x):
    try:return finite_positive(x)
    except (TypeError,ValueError,IndexError,KeyError,OverflowError):return None


def session_counter(tick,key,integer=False):
    try:
        value=float(tick[key][0])
        if math.isfinite(value) and value>=0 and (not integer or value.is_integer()):
            return int(value) if integer else value
    except (TypeError,ValueError,IndexError,KeyError,OverflowError):pass
    return None

def build_report(catalog,tickers,now,previous=None,catalog_at=0,error=""):
    previous=previous or {}
    prev_time=previous.get("observed_at",0)
    prev_rows={r["id"]:r for r in previous.get("pairs",[])} if 0<now-prev_time<=MAX_CHANGE_GAP and not previous.get("error") else {}
    rows=[]
    for ident,meta in sorted(catalog.items()):
        meta=meta if isinstance(meta,dict) else {}
        row={"id":ident,"symbol":meta.get("wsname") or meta.get("altname") or ident,
             "base":meta.get("base") or None,"quote":meta.get("quote") or None,
             "venue_status":meta.get("status") or "unknown","observed_at":None,"scan_state":"missing ticker",
             "bid":None,"ask":None,"bid_size":None,"ask_size":None,"mid":None,"spread_pct":None,"change_pct":None}
        if error:
            row["scan_state"]="feed failure"
        elif ident in tickers:
            try:
                bid,ask,mid,spread=parse_quote(tickers[ident])
                tick=tickers[ident]
                row.update(bid=bid,ask=ask,mid=mid,
                           bid_size=positive_size(tick["b"][2]) if len(tick["b"])>2 else None,
                           ask_size=positive_size(tick["a"][2]) if len(tick["a"])>2 else None,spread_pct=spread,observed_at=now,scan_state="quote observed",session_trade_count=session_counter(tick,"t",True),session_volume=session_counter(tick,"v"))
                prior=prev_rows.get(ident,{}).get("mid")
                if prior and 0<now-prev_time<=MAX_CHANGE_GAP:
                    row["change_pct"]=100*(mid/prior-1)
            except (TypeError,ValueError,KeyError,IndexError,OverflowError):
                row["scan_state"]="invalid ticker"
        rows.append(row)
    seen=[x for x in rows if x["scan_state"]=="quote observed"]
    online=[x for x in rows if x["venue_status"]=="online"]
    valid_online=[x for x in seen if x["venue_status"]=="online"]
    return {"venue":"Kraken","feed":"public REST batch survey","observed_at":now,"catalog_at":catalog_at,
            "catalog_age_seconds":max(0,now-catalog_at) if catalog_at else None,
            "error":error,"discovered_pairs":len(rows),"online_pairs":len(online),
            "observed_pairs":len(seen),"observed_online_pairs":len(valid_online),
            "distinct_discovered_base_assets":len({x["base"] for x in rows if x["base"]}),
            "distinct_observed_base_assets":len({x["base"] for x in seen if x["base"]}),
            "unmatched_ticker_count":len(set(tickers)-set(catalog)) if not error else 0,
            "pairs":rows,
            "limitations":["Catalog default spot currency pairs, which may include fiat pairs; not every cryptocurrency worldwide.",
                           "Quote freshness is local receipt; not last exchange event time.",
                           "Market survey is not agent strategy evaluation or evidence of profitability."]}


class Survey:
    def __init__(self,root,fetch=public_result,clock=time.time):
        self.path=Path(root)/"market-coverage-report.json"
        self.fetch=fetch
        self.clock=clock
        self.catalog={}
        self.catalog_at=0
        self.previous={}

    def cycle(self):
        now=int(self.clock())
        try:
            if not self.catalog or now-self.catalog_at>=CATALOG_SECONDS:
                catalog=self.fetch(CATALOG_URL)
                if not catalog:
                    raise ValueError("empty market catalog")
                self.catalog=catalog
                self.catalog_at=int(self.clock())
            tickers=self.fetch(TICKER_URL)
            report=build_report(self.catalog,tickers,int(self.clock()),self.previous,self.catalog_at)
        except Exception as exc:
            report=build_report(self.catalog,{},int(self.clock()),catalog_at=self.catalog_at,error=type(exc).__name__)
        tmp=self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(report,allow_nan=False),encoding="utf-8")
        tmp.replace(self.path)
        self.previous=report
        return report


def run(root):
    from broad_research import BroadResearch
    survey=Survey(root);research=BroadResearch(root)
    while True:
        try:
            result=survey.cycle()
            research.publish(research.process(result))
        except Exception as exc:
            print("Market survey/research error",type(exc).__name__,flush=True)
            # Report the fault; do not present a stale research file as fresh.
            try:research.publish({"observed_at":int(time.time()),"error":type(exc).__name__,"hypotheses":[],"recent_outcomes":[]})
            except OSError:pass
        time.sleep(POLL_SECONDS)


if __name__=="__main__":
    run(Path(__file__).resolve().parent)
