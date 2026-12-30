import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from candleqa import read_candles, read_closures, ClosedIntervals, compare, timestamp, main


class CandleQA(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "sample.csv"

    def write(self, data):
        self.path.write_text("timestamp,open,high,low,close\n" + data, encoding="utf-8")

    def test_utc_comparison_and_tolerance(self):
        a, left = read_candles("examples/source-a.csv", 300, timestamp("2026-01-01T00:15:00Z"))
        b, right = read_candles("examples/source-b.csv", 300, timestamp("2026-01-01T00:15:00Z"))
        self.assertEqual(left["excluded_incomplete_bars"], 1)
        self.assertEqual(right["excluded_incomplete_bars"], 1)
        self.assertEqual(compare(a, b, Decimal(".02"))["differences"], [])
        result = compare(a, b, Decimal(".01"))
        self.assertEqual(result["aligned_bars"], 3)
        self.assertEqual(result["differences"][0]["field"], "close")

    def test_missing_and_order(self):
        self.write("2026-01-01T00:10:00Z,1,2,0,1\n2026-01-01T00:00:00Z,1,2,0,1\n")
        _, result = read_candles(self.path, 300)
        self.assertEqual({f["kind"] for f in result["findings"]}, {"gap", "out_of_order"})
        self.assertEqual(result["findings"][-1]["missing_bars"], 1)

    def test_duplicate_quarantine(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T02:00:00+02:00,1,3,0,1\n")
        a, result = read_candles(self.path, 300)
        self.assertEqual(a, {})
        self.assertIn("duplicate", [f["kind"] for f in result["findings"]])

    def test_invalid_candle_and_timestamp(self):
        self.write("2026-01-01T00:00:00,1,2,0,1\n2026-01-01T00:03:00Z,1,2,0,1\n2026-01-01T00:05:00Z,1,0,2,3\n2026-01-01T00:10:00Z,1,Infinity,0,1\n")
        _, result = read_candles(self.path, 300)
        self.assertEqual([r["kind"] for r in result["findings"]], ["invalid_timestamp_or_row", "off_grid", "invalid_ohlc", "invalid_ohlc", "no_valid_completed_bars"])

    def test_missing_side(self):
        a, _ = read_candles("examples/source-a.csv", 300)
        b = a.copy()
        b.pop(min(b))
        self.assertEqual(compare(a, b, Decimal("0"))["only_left"], ["2026-01-01T00:00:00Z"])

    def test_cli_status_and_json(self):
        args = ["compare", "examples/source-a.csv", "examples/source-b.csv", "--seconds", "300", "--as-of", "2026-01-01T00:15:00Z"]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(args + ["--tolerance", ".02"]), 0)
        self.assertEqual(json.loads(out.getvalue())["comparison"]["aligned_bars"], 3)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(args + ["--tolerance", ".01"]), 1)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(args + ["--tolerance", "-1"]), 2)

    def test_header_and_empty_input(self):
        self.path.write_text("timestamp,open,high\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_candles(self.path, 300)
        self.write("")
        _, result = read_candles(self.path, 300)
        self.assertEqual(result["findings"], [{"kind": "no_valid_completed_bars"}])

    def closure_file(self, rows):
        path = self.path.with_name("closures.csv")
        path.write_text("start,end\n" + rows, encoding="utf-8")
        return path

    def test_planned_closure_exempts_only_covered_missing_bars(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:25:00Z,1,2,0,1\n")
        path = self.closure_file("2026-01-01T02:05:00+02:00,2026-01-01T02:15:00+02:00\n")
        windows = read_closures(path, 300)
        _, strict = read_candles(self.path, 300)
        self.assertEqual(strict["findings"][0]["missing_bars"], 4)
        _, report = read_candles(self.path, 300, closures=windows)
        self.assertEqual(report["planned_missing_bars"], 2)
        self.assertEqual(report["findings"][0]["missing_bars"], 2)
        self.assertEqual(report["findings"][0]["planned_missing_bars"], 2)

    def test_overlapping_adjacent_closures_merge_and_boundaries_are_half_open(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:25:00Z,1,2,0,1\n")
        path = self.closure_file("2026-01-01T00:15:00Z,2026-01-01T00:25:00Z\n"
                                 "2026-01-01T00:05:00Z,2026-01-01T00:15:00Z\n"
                                 "2026-01-01T00:10:00Z,2026-01-01T00:20:00Z\n")
        windows = read_closures(path, 300)
        self.assertEqual(len(windows.intervals), 1)
        self.assertTrue(windows.contains(timestamp("2026-01-01T00:05:00Z")))
        self.assertFalse(windows.contains(timestamp("2026-01-01T00:25:00Z")))
        _, report = read_candles(self.path, 300, closures=windows)
        self.assertEqual(report["planned_missing_bars"], 4)
        self.assertEqual(report["findings"], [])

    def test_bars_during_closures_are_flagged_not_discarded(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:05:00Z,1,2,0,1\n"
                   "2026-01-01T00:10:00Z,1,2,0,1\n")
        path = self.closure_file("2026-01-01T00:05:00Z,2026-01-01T00:10:00Z\n")
        bars, report = read_candles(self.path, 300, closures=read_closures(path, 300))
        self.assertEqual(len(bars), 3)
        self.assertEqual([r["kind"] for r in report["findings"]], ["bar_during_planned_closure"])
        self.assertEqual(report["planned_missing_bars"], 0)

    def test_invalid_closure_definitions_rejected(self):
        for data in ["2026-01-01T00:00:00,2026-01-01T00:05:00Z\n",
                     "2026-01-01T00:05:00Z,2026-01-01T00:05:00Z\n",
                     "2026-01-01T00:01:00Z,2026-01-01T00:05:00Z\n",
                     "2026-01-01T00:00:00Z\n"]:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    read_closures(self.closure_file(data), 300)

    def test_closure_cli_compare_and_default_strict(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:15:00Z,1,2,0,1\n")
        path = self.closure_file("2026-01-01T00:05:00Z,2026-01-01T00:15:00Z\n")
        args = ["compare", str(self.path), str(self.path), "--seconds", "300"]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(args + ["--closures", str(path)]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["closures"]["merged_windows"], 1)
        self.assertEqual(report["left"]["planned_missing_bars"], 2)
        self.assertEqual(report["right"]["planned_missing_bars"], 2)
        self.assertEqual(report["comparison"]["aligned_bars"], 2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(args), 1)

    def test_closure_union_counts_match_independent_slot_enumeration(self):
        rng = random.Random(2026)
        delta = timedelta(minutes=5)
        base = timestamp("2026-01-01T00:00:00Z")
        for _ in range(50):
            pairs = [tuple(sorted(rng.sample(range(30), 2))) for _ in range(6)]
            covered = {slot for start, end in pairs for slot in range(start, end)}
            windows = ClosedIntervals([(base + start * delta, base + end * delta)
                                       for start, end in pairs])
            a, b = sorted(rng.sample(range(31), 2))
            actual = windows.count_between(base + a * delta, base + b * delta, delta)
            self.assertEqual(actual, sum(slot in covered for slot in range(a, b)))
            self.assertEqual([windows.contains(base + x * delta) for x in range(30)],
                             [x in covered for x in range(30)])
