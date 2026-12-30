# Candle QA

[![Tests](https://github.com/thsekopo-commits/candle-qa-/actions/workflows/tests.yml/badge.svg)](https://github.com/thsekopo-commits/candle-qa-/actions/workflows/tests.yml)

**v0.4.2**

A small offline command-line utility for developers who need to catch timestamp and OHLC inconsistencies before loading a CSV into a financial chart, backtesting tool, or data pipeline. It does not recommend trades, connect to brokers, or download market data.

## Try it in 2 minutes

Python 3.10+ is sufficient (standard library only). From this folder:

```sh
python3 candleqa.py check examples/source-a.csv --seconds 300
python3 candleqa.py compare examples/source-a.csv examples/source-b.csv --seconds 300 --as-of 2026-01-01T00:15:00Z --tolerance 0.02
python3 -m unittest discover -s tests -v
```

All example values are synthetic. The second command compares three completed five-minute bars, aligns UTC and +02:00 timestamps, excludes the fourth incomplete bar, and passes because the one price difference equals the tolerance. Change the tolerance to 0.01: the same comparison returns exit 1 and flags a close difference of 0.02. See examples/sample-output.json.

## Optional installation

No install is needed to run the source commands above. For a reusable command in a virtual environment, install from the cloned repository:

```sh
python3 -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install .
candle-qa check examples/source-a.csv --seconds 300
```

This installs the local project and may download a build tool; the installed CLI has no third-party runtime dependencies and needs no network to check data. Candle QA has not been uploaded to PyPI.

## CSV input

Required case-sensitive header: timestamp,open,high,low,close. Extra named columns are ignored. Timestamps represent candle **open** time and must have an explicit ISO 8601 timezone offset, for example 2026-01-01T00:00:00Z or 2026-01-01T02:00:00+02:00. Timestamps, cutoffs and closure/window bounds must be exactly representable at microsecond precision; extra trailing fractional zeroes are accepted, but nonzero sub-microsecond digits and fractional-second timezone offsets are rejected.

- --seconds: positive fixed bar cadence (300 for 5 minutes). UTC epoch anchored. No inferred session schedule.
- --as-of: optional cutoff; exclude candles ending strictly later than this instant. Without it, all supplied rows are treated as completed. Always pass it for a snapshot containing a live/forming bar.
- --tolerance: absolute price-unit difference allowed per OHLC field, inclusive. Defaults to zero. Both inputs must describe the same symbol, price scale, interval, alignment, and quote type. The tool cannot verify equivalence for you.
- Exit 0: clean; exit 1: finding or unaligned/differing bars; exit 2: invalid args, file/header error (including malformed CSV quoting detected during parsing of candles or closures). A parsing error identifies the file and emits no partial JSON report.
- Reports are JSON. Check findings for malformed rows, nonfinite or inconsistent OHLC, off-grid timestamps, duplicate normalized timestamps, nonascending order and gaps. Duplicate bars are quarantined entirely rather than silently choosing one. Gaps are calculated between valid bars and can include invalid/duplicate rows. Empty data fails.
- The comparison lists timestamps present only in one valid dataset and per-field differences above tolerance.

For a one-off MetaTrader 5 Bars export, see the [manual recipe and opt-in TSV normalizer](docs/mt5-bar-export.md). The normalizer requires explicit verification of intraday open timestamps and the constant offset across the entire file; runtime MT5 export compatibility is not yet verified.

## Planned closures (optional)

By default the gap check is strict: every missing candle between valid bars is reported. For known market closures or documented maintenance windows, supply an explicit CSV with exactly `start,end` headers.

`start` and `end` are timezone-aware, cadence-aligned timestamps. Each window includes bar opens at its start and excludes opens at its end. Overlapping and adjacent windows are merged; only absent bars inside a window are counted as planned, and missing bars elsewhere still produce a gap finding. A real bar inside a declared closure is flagged and retained for comparison rather than silently discarded.

Try this synthetic example:

```sh
python3 candleqa.py check examples/closure-gap.csv --seconds 300
python3 candleqa.py check examples/closure-gap.csv --seconds 300 --closures examples/closures.csv
```

The first command reports two missing bars and exits 1. The second identifies both as planned and exits 0. Set `--closures` on `compare` only when the closure schedule applies equally to both inputs. The JSON reports `planned_missing_bars` and the number of merged windows when this option is used. No calendar or holidays are inferred; provide a schedule suitable for the actual instrument and provider.

## Expected completed-bar window (optional)

Without a declared window, data is checked between the first and last valid bars; the tool cannot know if earlier or later bars are missing. Use `--window START END` in either command to declare the complete bar-open interval you expected, including its start and excluding its end.

```sh
python3 candleqa.py compare examples/source-a.csv examples/source-b.csv --seconds 300 --as-of 2026-01-01T00:15:00Z --window 2026-01-01T00:00:00Z 2026-01-01T00:15:00Z --tolerance 0.02
```

Window boundaries must be timezone-aware and cadence-aligned. If `--as-of` is supplied, the window must end by that cutoff. Rows outside the window are excluded and counted separately; malformed timestamps still report errors. The output identifies leading, trailing, interior, and entirely missing windows and reports expected grid bars, valid completed bars, planned missing bars and unexplained missing bars. All missing bars within the explicit window are accounted for, including when closures are supplied. Even an all-closure window with zero valid data reports that there are no valid completed bars.

## Design

UTC-normalized bar keys avoid row-index comparisons; explicit cutoffs avoid accidental use of incomplete candles; Exact, bounded Decimal arithmetic avoids both binary floating-point and decimal-context rounding when comparing prices. OHLC values and tolerance must be finite, with at most 256 coefficient digits and a base-10 exponent between -256 and 256 (as parsed, before normalization). Out-of-range values report an invalid OHLC finding or an invalid tolerance argument instead of producing a rounded comparison. The CLI is dependency-free, network-free and read-only with respect to inputs. JSON output supports use in tests/CI. Whole datasets are held in memory.

No automatic session/holiday calendar, DST-aware market sessions, volume, resampling, tick rounding, live integration, strategy validation or broker equivalence claim. Weekend and exchange gaps can be legitimate; interpret the reported gaps in context. Cross-source comparisons do not establish feed accuracy or trading performance.

## Maintenance and licensing

Candle QA was developed with AI assistance under human direction. Changes should be reviewed and tested before release. See CONTRIBUTING.md for the workflow and LICENSE for the MIT terms.
