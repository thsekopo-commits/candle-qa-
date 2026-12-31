# Changelog

## 0.4.3

- Normalize ordinary dot-separated fractional seconds to exact microseconds so Python 3.10 accepts the same representable timestamps as newer Python versions.
- Add check and compare regressions for short fractions in candle timestamps, cutoffs and expected windows; lossy precision and fractional-second timezone offsets remain rejected.

## 0.4.2

- Reject timestamp precision loss that could turn off-grid bars into valid candles or alter a cutoff or planned closure. Accept fractional trailing zeroes that preserve the exact timestamp, and reject fractional-second timezone offsets.
- Add regression tests for rows, cutoffs, windows and closure definitions.

## 0.4.1

- Reject malformed quoted CSV fields during candle and closure parsing instead of accepting truncated files as clean or using a truncated closure to suppress a gap.
- Report structural CSV parser errors with the source filename and exit 2 without a partial JSON report; preserve normal quoted rows and ignored optional columns.

## 0.4.0

- Add opt-in normalization for the documented intraday MT5 Bars TSV layout, requiring explicitly verified open timestamps, cadence and one constant UTC offset.
- Preserve price text and original row order, validate the complete input before creating a new output, and never overwrite source files.
- Six CLI regression tests use synthetic data; actual terminal-export compatibility is not yet verified.

## 0.3.1

- Compare exact absolute price differences without rounding to the caller’s Decimal context.
- Bound parsed price and tolerance magnitudes; report out-of-range inputs rather than overflowing.
- Added precision, tolerance-boundary, extreme-input and carry regression tests.

## 0.3.0

- Optional explicit expected completed-bar window detects missing bars at both dataset boundaries as well as internal gaps.
- Added coverage totals and common-window comparison; explicit closure windows still apply.

## 0.2.1

- Added standard Python package metadata and an installable `candle-qa` command.
- CI verifies both source tests and the installed command.

## 0.2.0

- Optional explicit closure windows distinguish planned missing bars from unexplained gaps.
- Strict gap reporting remains the default. Actual bars during declared closures are flagged and retained.
- Added synthetic closure examples and regression coverage.

## 0.1.0

- Initial dependency-free CLI for checking and comparing candle CSV files.
