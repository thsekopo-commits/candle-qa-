# Check a one-off MetaTrader 5 bar export

This is a manual normalization recipe, not a native MT5 CSV importer. It works offline once you have a copy of the bar data. Actual export headers, separator, time basis and precision vary or may need verification. The sample below is synthetic; it has not been exported from a running MT5 terminal.

## 1. Export and identify the series

In the MT5 desktop terminal, open Market Watch's symbol-management dialog, select the Bars tab, choose the symbol and timeframe, request the history, and export it. See [MetaTrader's history download instructions](https://www.metatrader5.com/en/terminal/help/trading/market_watch#download). Use **Bars**, not a tick export, account history or the Market Watch quotes snapshot.

Keep the original file and record which symbol, price basis (for example bid or last), interval, time basis, snapshot cutoff and range it represents. Check the actual column names and separator. MetaTrader's [bar-file import documentation](https://www.metatrader5.com/en/releasenotes/terminal/page5) illustrates separate date and time fields, but that does not certify the header of your export.

## 2. Normalize a copy

Create a separate comma-separated UTF-8 file with exactly these five named fields: `timestamp,open,high,low,close`. Combine the date and time as the candle **open**, and attach an explicitly verified timezone offset or convert to UTC. Never guess the broker's time zone from the machine's clock, account location or current server offset. For a range spanning an offset change, determine the correct offset per row before conversion; a fixed offset is suitable only if verified for the entire range. Preserve all price digits; do not round or convert the decimal values through spreadsheet floating-point cells. Do not fill or interpolate missing candles.

For illustration only, these three sample rows have a known constant offset of +02:00. Their date and time are separate fields; the header/delimiter here is illustrative, not guaranteed to match MT5.

```csv
Date,Time,Open,High,Low,Close
2026.01.01,02:00:00,100.00,101.00,99.00,100.50
2026.01.01,02:10:00,100.50,102.00,100.00,101.00
2026.01.01,02:15:00,101.00,102.00,100.00,101.50
```

The normalized file (`bars-normalized.csv`) is:

```csv
timestamp,open,high,low,close
2026-01-01T00:00:00Z,100.00,101.00,99.00,100.50
2026-01-01T00:10:00Z,100.50,102.00,100.00,101.00
2026-01-01T00:15:00Z,101.00,102.00,100.00,101.50
```

## 3. Validate the completed interval

Assume a synthetic five-minute series with expected completed candle opens from midnight UTC up to, but not including, 00:15. From the Candle QA source directory:

```sh
python3 candleqa.py check bars-normalized.csv --seconds 300 --as-of 2026-01-01T00:15:00Z --window 2026-01-01T00:00:00Z 2026-01-01T00:15:00Z
```

The expected result is exit 1, 3 expected grid bars, 2 valid completed bars, 1 unexplained missing bar (00:05 UTC), and 1 row excluded outside the window (00:15 UTC). That last row is not part of the requested completed interval. To compare against another normalized export, use `compare` with both files and the same interval, cutoff and window. Compare only series with matching symbol, price basis, bar alignment and price scale. No broker/feed parity is implied.

## Why gaps need context

Data providers have different conventions. [Coinbase Exchange's candles documentation](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) warns that intervals without ticks can be omitted and data coverage can be incomplete. [Kraken's historical-data guide](https://docs.kraken.com/exchange/guides/general/historical-data) describes its REST OHLC endpoint returning candles with count zero when no trades occur. Kraken also includes the current, still-forming candle.

A gap alone does not establish a feed outage, and a provider's name alone does not prove why a specific candle is absent. Keep the default strict check; investigate the source and retention limits, and use explicit closure windows only for independently established closures. Never manufacture bars solely to make a check pass.
