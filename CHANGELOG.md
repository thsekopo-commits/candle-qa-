# Changelog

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
