import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "candleqa.py"
HEADER = "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
ROW = "2026.01.01\t00:00:00\t100.00000000000000000000000000000001\t101.00\t99.00\t100.50\t1\t0\t2\n"


class NormalizeMT5(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / "original.tsv"
        self.output = Path(self.temp.name) / "normalized.csv"
        self.source.write_text(HEADER + ROW, encoding="utf-8")

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(CLI), *args],
                              text=True, capture_output=True)

    def normalize(self, *args):
        return self.invoke("normalize-mt5", str(self.source), "--output", str(self.output),
                           "--utc-offset=+02:00", "--seconds", "300", "--confirm-intraday-open", *args)

    def test_utc_rollover_precision_and_check(self):
        source_before = self.source.read_bytes()
        self.assertEqual(self.normalize().returncode, 0)
        with self.output.open() as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1], ["2025-12-31T22:00:00Z", "100.00000000000000000000000000000001",
                                  "101.00", "99.00", "100.50"])
        self.assertEqual(self.source.read_bytes(), source_before)
        self.assertEqual(self.invoke("check", str(self.output), "--seconds", "300").returncode, 0)

    def test_refuse_overwrite(self):
        original = self.source.read_bytes()
        self.output.write_text("do not change")
        self.assertEqual(self.normalize().returncode, 2)
        self.assertEqual(self.output.read_text(), "do not change")
        self.assertEqual(self.normalize("--output", str(self.source)).returncode, 2)
        self.assertEqual(self.source.read_bytes(), original)

    def test_required_confirmation_and_offset(self):
        common = ["normalize-mt5", str(self.source), "--output", str(self.output), "--seconds", "300"]
        self.assertEqual(self.invoke(*common, "--confirm-intraday-open").returncode, 2)
        self.assertEqual(self.invoke(*common, "--utc-offset=+02:00").returncode, 2)
        self.assertFalse(self.output.exists())

    def test_invalid_inputs(self):
        variants = [
            HEADER.replace("\t", ",") + ROW,
            HEADER.replace("<TIME>\t", "") + ROW,
            "<DATE>\t<TIME>\t<BID>\t<ASK>\t<LAST>\t<VOLUME>\n",
            HEADER + ROW.replace("00:00:00", "00:00:01"),
            HEADER + ROW.replace("2026.01.01", "2026.02.31"),
            HEADER + ROW.replace("101.00", "bad"),
            HEADER + ROW.replace("101.00", "98"),
            HEADER + ROW.rstrip("\n") + "\textra\n",
            HEADER + ROW + "malformed\n",
            HEADER,
        ]
        for data in variants:
            with self.subTest(data=data):
                self.source.write_text(data, encoding="utf-8")
                self.assertEqual(self.normalize().returncode, 2)
                self.assertFalse(self.output.exists())

    def test_invalid_offset_or_daily(self):
        for args in (("--seconds", "86400"), ("--utc-offset=+02:60"), ("--utc-offset=UTC"),
                     ("--utc-offset=-00:99")):
            with self.subTest(args=args):
                self.assertEqual(self.normalize(*args).returncode, 2)
                self.assertFalse(self.output.exists())

    def test_bom_negative_offset(self):
        self.source.write_text(HEADER + ROW, encoding="utf-8-sig")
        self.assertEqual(self.normalize("--utc-offset=-03:30").returncode, 0)
        self.assertIn("2026-01-01T03:30:00Z", self.output.read_text())
