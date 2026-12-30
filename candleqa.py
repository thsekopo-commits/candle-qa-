"""Candle QA: inspect timestamped OHLC CSV files without a network."""
import argparse
import csv
import json
import sys
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

FIELDS = ("open", "high", "low", "close")
REQUIRED = ("timestamp", *FIELDS)


def timestamp(value):
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("timestamp requires timezone offset")
    return dt.astimezone(timezone.utc)


def stamp(dt):
    return dt.isoformat().replace("+00:00", "Z")


def number(value):
    d = Decimal(value.strip())
    if not d.is_finite():
        raise ValueError("number must be finite")
    return d


class ClosedIntervals:
    """Explicit, grid-aligned [start, end) windows with overlapping windows merged."""

    def __init__(self, intervals):
        merged = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        self.intervals = tuple(merged)
        self.starts = tuple(start for start, _ in merged)
        self.ends = tuple(end for _, end in merged)

    def contains(self, t):
        i = bisect_right(self.starts, t) - 1
        return i >= 0 and t < self.ends[i]

    def count_between(self, start, end, delta):
        """Count grid opens within [start, end) and the merged closure windows."""
        i = bisect_right(self.ends, start)
        count = 0
        while i < len(self.intervals) and self.starts[i] < end:
            lo, hi = self.intervals[i]
            count += (min(end, hi) - max(start, lo)) // delta
            i += 1
        return count


def read_closures(path, interval):
    """Read a start,end CSV of timezone-aware, cadence-aligned closure windows."""
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = timedelta(seconds=interval)
    windows = []
    with open(path, newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None or len(reader.fieldnames) != 2 or set(reader.fieldnames) != {"start", "end"}:
            raise ValueError(f"{path}: closure CSV requires exactly start,end headers")
        for row in reader:
            try:
                if None in row or row.get("start") is None or row.get("end") is None:
                    raise ValueError("CSV field count differs from header")
                start, end = timestamp(row["start"]), timestamp(row["end"])
                if start >= end:
                    raise ValueError("closure start must precede end")
                if (start - epoch) % delta or (end - epoch) % delta:
                    raise ValueError("closure boundaries must align to the candle cadence")
            except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{path}: closure row {reader.line_num}: {exc}") from exc
            windows.append((start, end))
    return ClosedIntervals(windows)


def read_candles(path, interval, as_of=None, closures=None):
    """Return unique valid completed bars and deterministic findings."""
    bars, findings, seen = {}, [], set()
    previous = None
    incomplete = 0
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = timedelta(seconds=interval)
    def note(kind, **details):
        findings.append({"kind": kind, **details})
    with open(path, newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or not set(REQUIRED).issubset(reader.fieldnames):
            raise ValueError(f"{path}: header requires unique {', '.join(REQUIRED)}")
        for row in reader:
            line = reader.line_num
            try:
                if None in row or any(row.get(k) is None for k in REQUIRED):
                    raise ValueError("CSV field count differs from header")
                t = timestamp(row["timestamp"])
            except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                note("invalid_timestamp_or_row", line=line, detail=str(exc))
                continue
            if as_of is not None and t + delta > as_of:
                incomplete += 1
                continue
            if closures is not None and closures.contains(t):
                note("bar_during_planned_closure", line=line, timestamp=stamp(t))
            duplicate = t in seen
            if duplicate:
                note("duplicate", line=line, timestamp=stamp(t))
                bars.pop(t, None)
            seen.add(t)
            if previous is not None and t < previous:
                note("out_of_order", line=line, timestamp=stamp(t))
            previous = t
            if (t - epoch) % delta:
                note("off_grid", line=line, timestamp=stamp(t))
                continue
            try:
                o, h, lo, c = values = tuple(number(row[k]) for k in FIELDS)
                if not (lo <= min(o, c) <= max(o, c) <= h):
                    raise ValueError("low <= open and close <= high required")
            except (InvalidOperation, ValueError, AttributeError, TypeError) as exc:
                note("invalid_ohlc", line=line, timestamp=stamp(t), detail=str(exc))
                continue
            if not duplicate:
                bars[t] = values
    # Gaps reflect missing valid unique grid bars, not necessarily missing source records.
    times = sorted(bars)
    planned_missing = 0
    for a, b in zip(times, times[1:]):
        steps = (b - a) // delta
        if steps > 1:
            planned = closures.count_between(a + delta, b, delta) if closures is not None else 0
            planned_missing += planned
            unexplained = steps - 1 - planned
            if unexplained:
                details = {"after": stamp(a), "before": stamp(b), "missing_bars": unexplained}
                if planned:
                    details["planned_missing_bars"] = planned
                note("gap", **details)
    if not bars:
        note("no_valid_completed_bars")
    report = {"file": str(path), "valid_completed_bars": len(bars),
              "excluded_incomplete_bars": incomplete, "findings": findings}
    if closures is not None:
        report["planned_missing_bars"] = planned_missing
    return bars, report


def compare(a, b, tolerance):
    a_only = sorted(a.keys() - b.keys())
    b_only = sorted(b.keys() - a.keys())
    shared = sorted(a.keys() & b.keys())
    differences = []
    for t in shared:
        for field, x, y in zip(FIELDS, a[t], b[t]):
            diff = abs(x - y)
            if diff > tolerance:
                differences.append({"timestamp": stamp(t), "field": field,
                                    "left": str(x), "right": str(y), "absolute_difference": str(diff)})
    return {"aligned_bars": len(shared), "only_left": [stamp(t) for t in a_only],
            "only_right": [stamp(t) for t in b_only], "differences": differences,
            "tolerance": str(tolerance)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("check", "compare"):
        p = sub.add_parser(mode)
        p.add_argument("left", type=Path)
        if mode == "compare":
            p.add_argument("right", type=Path)
            p.add_argument("--tolerance", default="0")
        p.add_argument("--seconds", type=int, required=True, help="Positive cadence in seconds, UTC epoch anchored")
        p.add_argument("--as-of", help="ISO timestamp with offset; exclude bars ending later than this")
        p.add_argument("--closures", type=Path, help="CSV of explicit planned closure windows (start,end)")
    args = parser.parse_args(argv)
    try:
        if args.seconds <= 0:
            raise ValueError("--seconds must be positive")
        as_of = timestamp(args.as_of) if args.as_of else None
        closures = read_closures(args.closures, args.seconds) if args.closures is not None else None
        a, left = read_candles(args.left, args.seconds, as_of, closures)
        report = {"mode": args.mode, "interval_seconds": args.seconds,
                  "as_of": stamp(as_of) if as_of is not None else None, "left": left}
        if closures is not None:
            report["closures"] = {"file": str(args.closures), "merged_windows": len(closures.intervals)}
        failed = bool(left["findings"])
        if args.mode == "compare":
            tolerance = number(args.tolerance)
            if tolerance < 0:
                raise ValueError("--tolerance must be nonnegative")
            b, right = read_candles(args.right, args.seconds, as_of, closures)
            comparison = compare(a, b, tolerance)
            report.update(right=right, comparison=comparison)
            failed = failed or bool(right["findings"] or comparison["only_left"] or comparison["only_right"]
                                    or comparison["differences"] or not comparison["aligned_bars"])
        print(json.dumps(report, indent=2))
        return int(failed)
    except (OSError, ValueError, OverflowError, InvalidOperation, csv.Error) as exc:
        print(f"candleqa: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
