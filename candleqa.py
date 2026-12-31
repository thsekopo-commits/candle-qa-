"""Candle QA: inspect timestamped OHLC CSV files without a network."""
import argparse
import csv
import json
import re
import sys
from bisect import bisect_right
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, Inexact, InvalidOperation, Overflow
from pathlib import Path

FIELDS = ("open", "high", "low", "close")
REQUIRED = ("timestamp", *FIELDS)
MAX_PRICE_DIGITS = 256
MAX_ABS_EXPONENT = 256


def timestamp(value):
    value = value.strip()
    # datetime stores microseconds and may silently truncate more precise
    # values into a valid grid slot. Fractional UTC offsets can also lose
    # precision, including nonzero offsets below one second becoming UTC.
    offset_fraction = re.search(r"[+-][0-9]{2}(?::?[0-9]{2}){0,2}[.,]([0-9]+)$", value)
    if offset_fraction and offset_fraction[1].strip("0"):
        raise ValueError("timezone offset must have whole-second precision")

    def exact_fraction(match):
        digits = match[2]
        if digits[6:].strip("0"):
            raise ValueError("timestamp precision exceeds microseconds")
        # Extra zeroes are exact, so retain the representable prefix.
        # Python 3.10 accepts only 3 or 6 fractional-second digits.
        # Pad only an ordinary extended-form seconds fraction, not an offset.
        if match[1] == "." and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}", value[:match.start()]):
            return "." + digits[:6].ljust(6, "0")
        return match[1] + digits[:6]

    value = re.sub(r"([.,])([0-9]+)", exact_fraction, value)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("timestamp requires timezone offset")
    return dt.astimezone(timezone.utc)


def stamp(dt):
    return dt.isoformat().replace("+00:00", "Z")


def number(value):
    d = Decimal(value.strip())
    if not d.is_finite():
        raise ValueError("number must be finite")
    parts = d.as_tuple()
    if len(parts.digits) > MAX_PRICE_DIGITS or abs(parts.exponent) > MAX_ABS_EXPONENT:
        raise ValueError("number exceeds 256 coefficient digits or exponent range [-256, 256]")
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


@contextmanager
def strict_csv_reader(source, path):
    """Reject malformed quoting before any report can be treated as clean."""
    reader = csv.DictReader(source, strict=True)
    try:
        yield reader
    except csv.Error as exc:
        raise ValueError(f"{path}: malformed CSV: {exc}") from exc


def read_closures(path, interval):
    """Read a start,end CSV of timezone-aware, cadence-aligned closure windows."""
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = timedelta(seconds=interval)
    windows = []
    with open(path, newline="", encoding="utf-8-sig") as source, strict_csv_reader(source, path) as reader:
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


def read_candles(path, interval, as_of=None, closures=None, window=None):
    """Return unique valid completed bars and deterministic findings."""
    bars, findings, seen = {}, [], set()
    previous = None
    incomplete = 0
    outside_window = 0
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = timedelta(seconds=interval)
    def note(kind, **details):
        findings.append({"kind": kind, **details})
    with open(path, newline="", encoding="utf-8-sig") as source, strict_csv_reader(source, path) as reader:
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
            if window is not None and not (window[0] <= t < window[1]):
                outside_window += 1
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
    unexplained_missing = 0

    def record_gap(start, end, after, before, kind="gap"):
        nonlocal planned_missing, unexplained_missing
        if start >= end:
            return
        total = (end - start) // delta
        planned = closures.count_between(start, end, delta) if closures is not None else 0
        planned_missing += planned
        unexplained = total - planned
        unexplained_missing += unexplained
        if unexplained:
            details = {"after": stamp(after) if after is not None else None,
                       "before": stamp(before) if before is not None else None,
                       "missing_bars": unexplained}
            if planned:
                details["planned_missing_bars"] = planned
            note(kind, **details)

    if window is not None:
        if not times:
            record_gap(window[0], window[1], None, None, "window_gap")
        else:
            record_gap(window[0], times[0], None, times[0], "leading_gap")
    for a, b in zip(times, times[1:]):
        record_gap(a + delta, b, a, b)
    if window is not None and times:
        record_gap(times[-1] + delta, window[1], times[-1], None, "trailing_gap")

    if not bars:
        note("no_valid_completed_bars")
    report = {"file": str(path), "valid_completed_bars": len(bars),
              "excluded_incomplete_bars": incomplete, "findings": findings}
    if closures is not None:
        report["planned_missing_bars"] = planned_missing
    if window is not None:
        report["excluded_outside_window"] = outside_window
        report["window_coverage"] = {"expected_grid_bars": (window[1] - window[0]) // delta,
                                     "valid_completed_bars": len(bars),
                                     "planned_missing_bars": planned_missing,
                                     "unexplained_missing_bars": unexplained_missing}
    return bars, report


def compare(a, b, tolerance):
    a_only = sorted(a.keys() - b.keys())
    b_only = sorted(b.keys() - a.keys())
    shared = sorted(a.keys() & b.keys())
    differences = []
    # The largest aligned coefficient spans MAX_PRICE_DIGITS plus twice
    # MAX_ABS_EXPONENT decimal places. One more digit covers a carry.
    # Set an independent context so global Decimal precision cannot hide a difference.
    exact = Context(prec=MAX_PRICE_DIGITS + 2 * MAX_ABS_EXPONENT + 1,
                    Emin=-1024, Emax=1024, traps=[InvalidOperation, Overflow, Inexact])
    for t in shared:
        for field, x, y in zip(FIELDS, a[t], b[t]):
            diff = exact.subtract(x, y).copy_abs()
            if diff > tolerance:
                differences.append({"timestamp": stamp(t), "field": field,
                                    "left": str(x), "right": str(y), "absolute_difference": str(diff)})
    return {"aligned_bars": len(shared), "only_left": [stamp(t) for t in a_only],
            "only_right": [stamp(t) for t in b_only], "differences": differences,
            "tolerance": str(tolerance)}


MT5_HEADER = ("<DATE>", "<TIME>", "<OPEN>", "<HIGH>", "<LOW>", "<CLOSE>",
              "<TICKVOL>", "<VOL>", "<SPREAD>")
MT5_DATE = re.compile(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}")
MT5_TIME = re.compile(r"[0-9]{2}:[0-9]{2}:[0-9]{2}")
PLAIN_DECIMAL = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
OFFSET = re.compile(r"([+-])([0-9]{2}):([0-9]{2})")


def normalize_mt5(source, output, offset, seconds):
    """Normalize an explicitly verified constant-offset intraday bar file."""
    match = OFFSET.fullmatch(offset)
    if not match or offset == "-00:00" or int(match[2]) > 23 or int(match[3]) > 59:
        raise ValueError("offset must be a numeric signed HH:MM (use +00:00 for UTC)")
    minutes = (60 * int(match[2]) + int(match[3])) * (-1 if match[1] == "-" else 1)
    zone = timezone(timedelta(minutes=minutes))
    if not 60 <= seconds < 86400 or seconds % 60:
        raise ValueError("normalizer requires a verified intraday, whole-minute interval")
    rows = []
    with source.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter="\t", strict=True, quoting=csv.QUOTE_NONE)
        if tuple(next(reader, [])) != MT5_HEADER:
            raise ValueError("expected exact tab-delimited MT5 angle-bracket bar header")
        for row in reader:
            try:
                if len(row) != len(MT5_HEADER):
                    raise ValueError("wrong field count")
                date, time, *rest = row
                prices = rest[:4]
                if not MT5_DATE.fullmatch(date) or not MT5_TIME.fullmatch(time):
                    raise ValueError("expected YYYY.MM.DD and HH:MM:SS")
                dt = datetime.strptime(date + " " + time, "%Y.%m.%d %H:%M:%S")
                if dt.second:
                    raise ValueError("expected a whole-minute intraday bar timestamp")
                # Validate but never round, reformat or use floats.
                if not all(PLAIN_DECIMAL.fullmatch(p) for p in prices):
                    raise ValueError("OHLC must be plain decimal text")
                o, h, lo, c = map(number, prices)
                if not lo <= min(o, c) <= max(o, c) <= h:
                    raise ValueError("inconsistent OHLC")
                if not all(re.fullmatch(r"[0-9]+", n) for n in rest[4:]):
                    raise ValueError("volume/spread columns must be nonnegative integers")
                rows.append((stamp(dt.replace(tzinfo=zone).astimezone(timezone.utc)), *prices))
            except (ValueError, OverflowError, InvalidOperation) as exc:
                raise ValueError(f"MT5 row {reader.line_num}: {exc}") from exc
    if not rows:
        raise ValueError("no bar rows")
    # Open exclusively only after validating all input; never overwrite or edit input.
    with output.open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(REQUIRED)
        writer.writerows(rows)
    return len(rows)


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
        p.add_argument("--window", nargs=2, metavar=("START", "END"), help="Expected complete UTC-grid bar-open window [START, END)")
    p = sub.add_parser("normalize-mt5", help="Offline conversion of one verified MT5 intraday bar TSV schema")
    p.add_argument("left", type=Path)
    p.add_argument("--output", type=Path, required=True, help="New CSV; never overwrite")
    p.add_argument("--utc-offset", required=True, help="Verified fixed offset, e.g. +02:00 or --utc-offset=-03:30")
    p.add_argument("--seconds", type=int, required=True, help="Verified intraday bar cadence in seconds")
    p.add_argument("--confirm-intraday-open", action="store_true", required=True,
                   help="Confirm source uses intraday bar opens and stated offset throughout")
    args = parser.parse_args(argv)
    try:
        if args.mode == "normalize-mt5":
            count = normalize_mt5(args.left, args.output, args.utc_offset, args.seconds)
            print(json.dumps({"mode": args.mode, "rows_written": count, "output": str(args.output)}))
            return 0
        if args.seconds <= 0:
            raise ValueError("--seconds must be positive")
        as_of = timestamp(args.as_of) if args.as_of else None
        window = None
        if args.window is not None:
            start, end = map(timestamp, args.window)
            epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
            delta = timedelta(seconds=args.seconds)
            if start >= end:
                raise ValueError("window start must precede end")
            if (start - epoch) % delta or (end - epoch) % delta:
                raise ValueError("window boundaries must align to the candle cadence")
            if as_of is not None and end > as_of:
                raise ValueError("window must end by --as-of (all expected bars must be completed)")
            window = (start, end)
        closures = read_closures(args.closures, args.seconds) if args.closures is not None else None
        a, left = read_candles(args.left, args.seconds, as_of, closures, window)
        report = {"mode": args.mode, "interval_seconds": args.seconds,
                  "as_of": stamp(as_of) if as_of is not None else None, "left": left}
        if window is not None:
            report["window"] = {"start": stamp(window[0]), "end": stamp(window[1])}
        if closures is not None:
            report["closures"] = {"file": str(args.closures), "merged_windows": len(closures.intervals)}
        failed = bool(left["findings"])
        if args.mode == "compare":
            tolerance = number(args.tolerance)
            if tolerance < 0:
                raise ValueError("--tolerance must be nonnegative")
            b, right = read_candles(args.right, args.seconds, as_of, closures, window)
            comparison = compare(a, b, tolerance)
            report.update(right=right, comparison=comparison)
            failed = failed or bool(right["findings"] or comparison["only_left"] or comparison["only_right"]
                                    or comparison["differences"] or not comparison["aligned_bars"])
        print(json.dumps(report, indent=2))
        return int(failed)
    except (OSError, ValueError, OverflowError, InvalidOperation, Overflow, Inexact, csv.Error) as exc:
        print(f"candleqa: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
