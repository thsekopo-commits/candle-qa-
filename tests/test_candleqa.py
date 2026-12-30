import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal
from pathlib import Path
from candleqa import read_candles, compare, timestamp, main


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
