import unittest
from unittest.mock import patch

import historical_research as h


def bars(n, price=100):
    return [h.Bar(i*h.HOUR, price, price+1, price-1, price, 10) for i in range(n)]


class HistoricalResearchTests(unittest.TestCase):
    def test_fee_and_friction(self):
        self.assertLess(h.net_return(100, 100), -.010)
        self.assertGreater(h.net_return(100, 103), 0)
        self.assertLess(h.net_return(100, 103, 2*h.FRICTION), h.net_return(100, 103))

    def test_uncommitted_last_row_excluded(self):
        rows = [[i*h.HOUR, "100", "101", "99", "100", "100", "10", 3] for i in range(4)]
        payload = {"error": [], "result": {"test": rows, "last": 0}}
        self.assertEqual(len(h.parse_response(payload, 10*h.HOUR)), 3)
        self.assertEqual(len(h.parse_response(payload, 2*h.HOUR)), 2)

    def test_bad_ohlc_rejected(self):
        payload = {"error": [], "result": {"test": [[0, 100, 90, 99, 100, 100, 1, 1], [3600]*8]}}
        with self.assertRaises(ValueError):
            h.parse_response(payload, 10*h.HOUR)

    def test_next_open_exit_and_partition_bounds(self):
        seq = bars(100)
        with patch.object(h, "signals", return_value={h.NAMES[0]}) as signal:
            rows = h.opportunities(seq, {}, 50*h.HOUR, 80*h.HOUR)
        self.assertEqual(rows[0][:2], (50*h.HOUR, 62*h.HOUR))
        self.assertEqual(rows[-1][1], 79*h.HOUR)
        self.assertEqual(signal.call_args_list[0].args[0][-1].t, 49*h.HOUR)

    def test_gap_is_not_silently_bridged(self):
        seq = bars(100)
        del seq[60]
        self.assertEqual(h.opportunities(seq, {}, 50*h.HOUR, 70*h.HOUR), [])

    def test_nonoverlap_baseline_and_clusters(self):
        seq = bars(120)
        with patch.object(h, "signals", return_value={h.NAMES[0]}):
            result = h.evaluate_partition({"XBTGBP": seq, "ETHGBP": seq}, 48*h.HOUR, 110*h.HOUR)
        row = result["results"][h.NAMES[0]]
        self.assertEqual(row["trades"], 10)
        self.assertEqual(row["clusters"], 5)
        self.assertEqual(row["wins"], 0)
        self.assertAlmostEqual(row["matched_random_expected_net_pct"], row["mean_net_pct"])
        self.assertEqual(result["results"][h.NAMES[1]]["trades"], 0)

    def test_no_future_benchmark_lookup(self):
        hist = bars(h.LOOKBACK)
        altered = h.Bar(hist[-1].t, 105, 106, 104, 105, 20)
        hist[-1] = altered
        self.assertEqual(h.signals(hist, {}), h.signals(hist, {altered.t+h.HOUR: altered}))


if __name__ == "__main__":
    unittest.main()
