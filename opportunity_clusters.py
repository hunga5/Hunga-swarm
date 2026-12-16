"""Read-only diagnostics for simulated fills. No execution or financial side effects."""
from collections import Counter, defaultdict
from collections.abc import Mapping
from math import exp, isfinite, log
from statistics import mean

BUCKET_SECONDS = 30

def field(fill, name, default=None):
    return fill.get(name, default) if isinstance(fill, Mapping) else getattr(fill, name, default)

def cluster_key(fill, bucket_seconds=BUCKET_SECONDS):
    """Use actual direction, not the sign of P&L. Missing side means long
    for SWARM V5's existing long-only ledger."""
    if not isinstance(bucket_seconds, int) or bucket_seconds <= 0:
        raise ValueError("bucket_seconds must be a positive integer")
    strategy = field(fill, "strategy")
    market = field(fill, "market")
    opened = field(fill, "opened")
    if not isinstance(strategy, str) or not strategy or not isinstance(market, str) or "/" not in market:
        raise ValueError("Missing strategy or BASE/QUOTE market")
    if not isinstance(opened, (int, float)) or not isfinite(opened) or opened < 0:
        raise ValueError("Invalid opened timestamp")
    parent = field(fill, "base_id") or strategy.split("__", 1)[0]
    asset = market.split("/", 1)[0].upper()
    asset = {"XBT": "BTC"}.get(asset, asset)
    raw = field(fill, "direction")
    if raw is None:
        raw = field(fill, "side")
    if raw is None:
        raw = 1  # V5 spot fills are long-only
    if isinstance(raw, str):
        raw = raw.lower()
    if raw in (1, "1", "+1", "long", "buy", "b"):
        direction = 1
    elif raw in (-1, "-1", "short", "sell", "s"):
        direction = -1
    else:
        raise ValueError("Unknown trade direction")
    return parent, asset, direction, int(opened // bucket_seconds)

def group_fills(fills, bucket_seconds=BUCKET_SECONDS):
    grouped = defaultdict(list)
    for fill in fills:
        grouped[cluster_key(fill, bucket_seconds)].append(fill)
    return dict(grouped)

def diversity_score(clusters):
    """One vote per cluster. Entropy over (parent, asset, direction), not time.
    Effective categories and fill-to-cluster ratio are descriptive only."""
    n = len(clusters)
    total = sum(len(group) for group in clusters.values())
    counts = Counter(key[:3] for key in clusters)
    entropy = -sum((v/n)*log(v/n) for v in counts.values()) if n else 0.0
    return {
        "clusters": n, "fills": total,
        "cluster_to_fill_ratio": n/total if total else None,
        "categories": len(counts),
        "shannon_nats": entropy,
        "effective_categories": exp(entropy) if n else 0.0,
        "normalized_entropy": entropy/log(len(counts)) if len(counts)>1 else 0.0,
    }

def cluster_expectancy(clusters):
    """Each cluster receives equal weight, irrespective of the number of agents.
    mean_net is the mean account-level net P&L within each cluster, then across
    clusters. It is not the sum of account profits or a portfolio return."""
    outcomes = []
    for fills in clusters.values():
        values = [field(fill, "net") for fill in fills]
        if not values or any(not isinstance(v, (int, float)) or not isfinite(v) for v in values):
            raise ValueError("Missing or invalid net P&L")
        outcomes.append(mean(values))
    n = len(outcomes)
    return {
        "clusters": n,
        "fills": sum(len(fills) for fills in clusters.values()),
        "mean_net": mean(outcomes) if n else None,
        "positive_pct": 100*sum(v>0 for v in outcomes)/n if n else None,
        "negative_pct": 100*sum(v<0 for v in outcomes)/n if n else None,
        "flat_pct": 100*sum(v==0 for v in outcomes)/n if n else None,
    }
