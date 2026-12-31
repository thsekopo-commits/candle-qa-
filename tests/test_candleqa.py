import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import timedelta
from decimal import Decimal, localcontext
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

    def test_exact_decimal_comparison_below_and_above_tolerance(self):
        left = self.path.with_name("left.csv")
        right = self.path.with_name("right.csv")
        a = "1.00000000000000000000000000000001"
        b = "2.00000000000000000000000000000002"
        header = "timestamp,open,high,low,close\n"
        def write(path, value):
            path.write_text(header + "2026-01-01T00:00:00Z," + ",".join([value] * 4) + "\n",
                            encoding="utf-8")
        write(left, a)
        write(right, b)
        args = ["compare", str(left), str(right), "--seconds", "300"]
        out = io.StringIO()
        with localcontext() as ctx, redirect_stdout(out):
            ctx.prec = 5
            self.assertEqual(main(args + ["--tolerance", "1"]), 1)
        result = json.loads(out.getvalue())["comparison"]["differences"]
        self.assertEqual(len(result), 4)
        self.assertEqual(Decimal(result[0]["absolute_difference"]),
                         Decimal("1.00000000000000000000000000000001"))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(args + ["--tolerance", "1.00000000000000000000000000000001"]), 0)

    def test_extreme_number_rejected_with_findings_not_crash(self):
        for value in ["1e1000000", "1e-257", "1" * 257]:
            with self.subTest(value=value):
                self.write("2026-01-01T00:00:00Z," + ",".join([value] * 4) + "\n")
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["check", str(self.path), "--seconds", "300"]), 1)
                self.assertEqual(json.loads(out.getvalue())["left"]["findings"][0]["kind"], "invalid_ohlc")
        self.write("2026-01-01T00:00:00Z,1,1,1,1\n")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["compare", str(self.path), str(self.path), "--seconds", "300",
                                   "--tolerance", "1e1000000"]), 2)

    def test_maximum_supported_decimal_span_and_carry(self):
        t = timestamp("2026-01-01T00:00:00Z")
        high = Decimal("9" * 256 + "e256")
        low = Decimal("-1e-256")
        result = compare({t: (high,)*4}, {t: (low,)*4}, high)
        self.assertEqual(len(result["differences"]), 4)
        expected = Decimal("9" * 256 + "0" * 511 + "1e-256")
        self.assertEqual(Decimal(result["differences"][0]["absolute_difference"]), expected)
        magnitude = Decimal("9" * 256 + "e-256")
        result = compare({t: (magnitude,)*4}, {t: (magnitude.copy_negate(),)*4}, Decimal("0"))
        self.assertEqual(Decimal(result["differences"][0]["absolute_difference"]),
                         Decimal("1" + "9" * 255 + "8e-256"))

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

    def test_timestamp_precision_cannot_hide_off_grid_rows(self):
        cases = [
            "2026-01-01T00:00:00.0000001Z",
            "2026-01-01T00:00:00,0000009Z",
            "2026-01-01T00:00:00+00:00:00.500000",
            "2026-01-01T00:00:00-00:00:00.5",
        ]
        for value in cases:
            with self.subTest(value=value):
                self.write(f'"{value}",1,2,0,1\n2026-01-01T00:05:00Z,1,2,0,1\n')
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["check", str(self.path), "--seconds", "300"]), 1)
                report = json.loads(out.getvalue())["left"]
                self.assertEqual(report["valid_completed_bars"], 1)
                self.assertEqual(report["findings"][0]["kind"], "invalid_timestamp_or_row")

    def test_exact_precision_and_whole_second_offset_still_normalize(self):
        base = timestamp("2026-01-01T00:00:00Z")
        for value in [
            "2026-01-01T00:00:00.000000000Z",
            "2026-01-01T02:00:00.000000000+02:00",
            "2026-01-01T00:00:30+00:00:30",
        ]:
            with self.subTest(value=value):
                self.assertEqual(timestamp(value), base)
        self.assertEqual(timestamp("2026-01-01T00:00:00.123456000Z"),
                         base + timedelta(microseconds=123456))
        self.write("2026-01-01T00:00:00.000001Z,1,2,0,1\n")
        _, report = read_candles(self.path, 300)
        self.assertEqual(report["findings"][0]["kind"], "off_grid")

    def test_lossy_precision_in_cutoff_window_and_closures_is_fatal(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:15:00Z,1,2,0,1\n")
        value = "2026-01-01T00:05:00.0000001Z"
        closure = self.closure_file(f"{value},2026-01-01T00:15:00Z")
        for extra in [
            ["--as-of", value],
            ["--window", value, "2026-01-01T00:20:00Z"],
            ["--closures", str(closure)],
        ]:
            with self.subTest(extra=extra):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(main(["check", str(self.path), "--seconds", "300"] + extra), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("precision", err.getvalue())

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

    def test_malformed_csv_quote_fails_check_and_compare(self):
        valid = self.path.with_name("valid.csv")
        valid.write_text("timestamp,open,high,low,close\n2026-01-01T00:00:00Z,1,2,0,1\n",
                         encoding="utf-8")
        malformed = [
            'timestamp,open,high,low,close\n2026-01-01T00:00:00Z,1,2,0,"1',
            'timestamp,open,high,low,close\n2026-01-01T00:00:00Z,1,2,0,"1" ',
            'timestamp,open,high,low,"close',
        ]
        for data in malformed:
            self.path.write_text(data, encoding="utf-8")
            for args in [
                ["check", str(self.path), "--seconds", "300"],
                ["compare", str(valid), str(self.path), "--seconds", "300"],
            ]:
                with self.subTest(data=data, args=args):
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        self.assertEqual(main(args), 2)
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn(str(self.path), err.getvalue())
                    self.assertIn("malformed CSV", err.getvalue())

    def test_truncated_closure_csv_cannot_exempt_gaps(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:15:00Z,1,2,0,1\n")
        path = self.closure_file('2026-01-01T00:05:00Z,"2026-01-01T00:15:00Z')
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["check", str(self.path), "--seconds", "300",
                                   "--closures", str(path)]), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn(str(path), err.getvalue())
        self.assertIn("malformed CSV", err.getvalue())

    def test_valid_quoted_csv_and_ignored_optional_column(self):
        self.path.write_text(
            'timestamp,open,high,low,close,notes\n'
            '"2026-01-01T00:00:00Z","1","2","0","1","multiline, \n'
            'doubled ""quote"""\n\n'
            '"2026-01-01T00:05:00Z","1","2","0","1"\n'
            '"2026-01-01T00:15:00Z","1","2","0","1",\n',
            encoding="utf-8",
        )
        path = self.closure_file('"2026-01-01T00:10:00Z","2026-01-01T00:15:00Z"')
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["check", str(self.path), "--seconds", "300",
                                   "--closures", str(path)]), 0)
        report = json.loads(out.getvalue())["left"]
        self.assertEqual(report["valid_completed_bars"], 3)
        self.assertEqual(report["planned_missing_bars"], 1)
        self.assertEqual(report["findings"], [])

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

    def test_window_detects_missing_edges_and_excludes_outside_data(self):
        self.write("2026-01-01T00:00:00Z,1,2,0,1\n2026-01-01T00:10:00Z,1,2,0,1\n"
                   "2026-01-01T00:15:00Z,1,2,0,1\n2026-01-01T00:25:00Z,1,2,0,1\n")
        window = tuple(map(timestamp, ["2026-01-01T00:05:00Z", "2026-01-01T00:25:00Z"]))
        bars, result = read_candles(self.path, 300, window=window)
        self.assertEqual(len(bars), 2)
        self.assertEqual(result["excluded_outside_window"], 2)
        self.assertEqual([x["kind"] for x in result["findings"]], ["leading_gap", "trailing_gap"])
        self.assertEqual(result["window_coverage"], {"expected_grid_bars":4, "valid_completed_bars":2,
                         "planned_missing_bars":0, "unexplained_missing_bars":2})

    def test_window_no_data_counts_entire_expected_span(self):
        self.write("")
        window = tuple(map(timestamp, ["2026-01-01T00:00:00Z", "2026-01-01T00:15:00Z"]))
        path = self.closure_file("2026-01-01T00:05:00Z,2026-01-01T00:10:00Z\n")
        _, result = read_candles(self.path, 300, closures=read_closures(path,300), window=window)
        self.assertEqual([x["kind"] for x in result["findings"]], ["window_gap", "no_valid_completed_bars"])
        self.assertEqual(result["window_coverage"]["expected_grid_bars"],3)
        self.assertEqual(result["window_coverage"]["unexplained_missing_bars"],2)
        self.assertEqual(result["planned_missing_bars"],1)

    def test_window_closures_explain_edges_but_not_other_gaps(self):
        self.write("2026-01-01T00:05:00Z,1,2,0,1\n2026-01-01T00:15:00Z,1,2,0,1\n")
        window = tuple(map(timestamp, ["2026-01-01T00:00:00Z", "2026-01-01T00:25:00Z"]))
        path = self.closure_file("2026-01-01T00:00:00Z,2026-01-01T00:05:00Z\n"
                                 "2026-01-01T00:20:00Z,2026-01-01T00:25:00Z\n")
        _, result = read_candles(self.path, 300, closures=read_closures(path,300), window=window)
        self.assertEqual([x["kind"] for x in result["findings"]], ["gap"])
        self.assertEqual(result["window_coverage"], {"expected_grid_bars":5, "valid_completed_bars":2,
                         "planned_missing_bars":2, "unexplained_missing_bars":1})

    def test_window_compare_cli_preserves_expected_bars_and_validates_alignment(self):
        args = ["compare", "examples/source-a.csv", "examples/source-b.csv", "--seconds", "300",
                "--as-of", "2026-01-01T00:15:00Z", "--tolerance", ".02"]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(args+["--window","2026-01-01T00:00:00Z","2026-01-01T00:15:00Z"]),0)
        report=json.loads(out.getvalue())
        self.assertEqual(report["left"]["window_coverage"]["expected_grid_bars"],3)
        self.assertEqual(report["right"]["excluded_outside_window"],1)
        for start,end in [("2026-01-01T00:01:00Z","2026-01-01T00:15:00Z"),
                          ("2026-01-01T00:00:00Z","2026-01-01T00:20:00Z"),
                          ("2026-01-01T00:10:00Z","2026-01-01T00:00:00Z")]:
            with self.subTest(start=start,end=end), redirect_stderr(io.StringIO()):
                self.assertEqual(main(args+["--window",start,end]),2)

    def test_default_still_does_not_report_implicit_edges(self):
        self.write("2026-01-01T00:10:00Z,1,2,0,1\n")
        _, report = read_candles(self.path,300)
        self.assertEqual(report["findings"],[])
        self.assertNotIn("window_coverage",report)

    def test_window_coverage_matches_independent_grid_partition(self):
        rng = random.Random(70)
        delta = timedelta(minutes=5)
        base = timestamp("2026-01-01T00:00:00Z")
        for _ in range(25):
            expected = set(range(2,18))
            observed = set(rng.sample(range(20),8))
            planned = set(range(6,9)) | set(range(12,14))
            rows = "".join((base + i * delta).isoformat() + ",1,2,0,1\n" for i in sorted(observed))
            self.write(rows)
            windows = ClosedIntervals([(base + 6*delta,base + 9*delta),
                                       (base + 12*delta,base + 14*delta)])
            _, result = read_candles(self.path, 300, closures=windows, window=(base+2*delta,base+18*delta))
            missing = expected - observed
            self.assertEqual(result["window_coverage"], {
                "expected_grid_bars":len(expected),
                "valid_completed_bars":len(expected & observed),
                "planned_missing_bars":len(missing & planned),
                "unexplained_missing_bars":len(missing - planned),
            })

    def test_short_exact_fractional_seconds_are_runtime_independent(self):
        base = timestamp("2026-01-01T00:00:00Z")
        for digits in ("0", "00", "000", "0000", "00000", "000000", "000000000"):
            with self.subTest(digits=digits):
                self.assertEqual(timestamp(f"2026-01-01T00:00:00.{digits}Z"), base)
                self.assertEqual(timestamp(f"2026-01-01T02:00:00.{digits}+02:00"), base)
        self.assertEqual(timestamp("2026-01-01T00:00:00.12Z"), base + timedelta(microseconds=120000))
        self.write("2026-01-01T00:00:00.0Z,1,2,0,1\n2026-01-01T00:05:00.00Z,1,2,0,1\n")
        right = self.path.with_name("right.csv")
        right.write_text("timestamp,open,high,low,close\n2026-01-01T02:00:00.0000+02:00,1,2,0,1\n2026-01-01T02:05:00.00000+02:00,1,2,0,1\n", encoding="utf-8")
        for args in (["check", str(self.path)], ["compare", str(self.path), str(right)]):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(args + ["--seconds", "300", "--as-of", "2026-01-01T00:10:00.0Z", "--window", "2026-01-01T00:00:00.00Z", "2026-01-01T00:10:00.0000Z"]), 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report["left"]["valid_completed_bars"], 2)
            if args[0] == "compare":
                self.assertEqual(report["comparison"]["aligned_bars"], 2)
