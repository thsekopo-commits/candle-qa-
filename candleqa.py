"""Candle QA: inspect timestamped OHLC CSV files without a network."""
import argparse
import csv
import json
import sys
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


def read_candles(path, interval, as_of=None):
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
    for a, b in zip(times, times[1:]):
        steps = (b - a) // delta
        if steps > 1:
            note("gap", after=stamp(a), before=stamp(b), missing_bars=steps - 1)
    if not bars:
        note("no_valid_completed_bars")
    return bars, {"file": str(path), "valid_completed_bars": len(bars),
                  "excluded_incomplete_bars": incomplete, "findings": findings}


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
    args = parser.parse_args(argv)
    try:
        if args.seconds <= 0:
            raise ValueError("--seconds must be positive")
        as_of = timestamp(args.as_of) if args.as_of else None
        a, left = read_candles(args.left, args.seconds, as_of)
        report = {"mode": args.mode, "interval_seconds": args.seconds,
                  "as_of": stamp(as_of) if as_of is not None else None, "left": left}
        failed = bool(left["findings"])
        if args.mode == "compare":
            tolerance = number(args.tolerance)
            if tolerance < 0:
                raise ValueError("--tolerance must be nonnegative")
            b, right = read_candles(args.right, args.seconds, as_of)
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
