from collections import namedtuple
import unittest
from opportunity_clusters import cluster_key, group_fills, diversity_score, cluster_expectancy

def fill(strategy="quote-drift", market="XRP/GBP", opened=120, net=0.25, **kw):
    return dict(strategy=strategy, market=market, opened=opened, net=net, **kw)

class ClusterTests(unittest.TestCase):
    def test_correlated_variants_and_loss_direction(self):
        data = [fill(net=.25), fill("quote-drift__depth-build", net=-.15),
                fill("quote-drift__vol-expanding", net=.20)]
        c = group_fills(data)
        self.assertEqual(len(c), 1)
        self.assertEqual(cluster_key(data[1]), ("quote-drift", "XRP", 1, 4))
        self.assertAlmostEqual(diversity_score(c)["cluster_to_fill_ratio"], 1/3)
        self.assertEqual(diversity_score(c)["effective_categories"], 1)
        self.assertAlmostEqual(cluster_expectancy(c)["mean_net"], .10)
        self.assertEqual(cluster_expectancy(c)["positive_pct"], 100)

    def test_distinct_categories(self):
        c = group_fills([fill(net=.3), fill("sell-exhaustion","ETH/GBP",net=-.2),
                        fill("range-break","SOL/GBP",net=.1)])
        self.assertEqual(len(c), 3)
        self.assertAlmostEqual(diversity_score(c)["effective_categories"], 3)
        self.assertAlmostEqual(diversity_score(c)["normalized_entropy"], 1)
        self.assertAlmostEqual(cluster_expectancy(c)["mean_net"], .2/3)
        self.assertAlmostEqual(cluster_expectancy(c)["positive_pct"], 200/3)

    def test_bucket_boundary_aliases_and_actual_short(self):
        a = fill(market="XBT/GBP", opened=149, net=-.5)
        b = fill(market="BTC/USD", opened=149, net=.5, side="long")
        self.assertEqual(cluster_key(a), cluster_key(b))
        self.assertNotEqual(cluster_key(b), cluster_key(fill(market="BTC/USD", opened=150)))
        self.assertNotEqual(cluster_key(b), cluster_key(fill(market="BTC/USD", opened=149, side=-1)))

    def test_named_fields_empty_and_equal_cluster_weight(self):
        F = namedtuple("F", "strategy market opened net")
        c = group_fills([F("quote-drift","XRP/GBP",120,1.0)]*100 +
                        [F("sell-exhaustion","ETH/GBP",120,-1.0)])
        self.assertEqual(cluster_expectancy(c)["mean_net"], 0)
        self.assertEqual(cluster_expectancy(c)["positive_pct"], 50)
        self.assertIsNone(cluster_expectancy({})["mean_net"])
        self.assertIsNone(diversity_score({})["cluster_to_fill_ratio"])

    def test_invalid_fields(self):
        with self.assertRaises(ValueError):
            cluster_key(fill(opened=-1))
        with self.assertRaises(ValueError):
            cluster_key(fill(side="unknown"))
        with self.assertRaises(ValueError):
            cluster_expectancy(group_fills([fill(net=float("nan"))]))

if __name__ == "__main__":
    unittest.main()
