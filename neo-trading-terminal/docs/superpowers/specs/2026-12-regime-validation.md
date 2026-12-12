# NIFTY market regime and covered-call overlays

**Not yet validated.** This retrospective comparison measures the incremental return of selling one call against held shares. A negative result means the stock alone earned more. Each expiry gets equal weight after averaging returns across eligible stocks.

## Target of 30 calendar days

| Regime | Stock cycles | Expiries | Mean | Median | Positive expiries |
|---|---:|---:|---:|---:|---:|
| Sideways, calm | 1,264 | 7 | +1.098% | +1.011% | 6 |
| Choppy, volatile | 1,345 | 8 | +0.552% | +0.188% | 5 |
| Trending, calm | 1,215 | 7 | +0.907% | +1.214% | 6 |
| Breakout, volatile | 1,897 | 11 | -1.124% | -0.355% | 4 |
| Unclear | 4,441 | 25 | -0.344% | +0.005% | 13 |
| Not available | 0 | 0 | — | — | — |
| All | 10,162 | 58 | -0.043% | +0.339% | 34 |

## Exact 30-day fills only

| Regime | Stock cycles | Expiries | Mean | Median | Positive expiries |
|---|---:|---:|---:|---:|---:|
| Sideways, calm | 649 | 4 | +0.808% | +0.816% | 3 |
| Choppy, volatile | 965 | 6 | +1.134% | +0.829% | 5 |
| Trending, calm | 1,215 | 7 | +0.907% | +1.214% | 6 |
| Breakout, volatile | 1,165 | 7 | -0.259% | -0.315% | 3 |
| Unclear | 3,072 | 18 | -0.509% | -0.749% | 8 |
| Not available | 0 | 0 | — | — | — |
| All | 7,066 | 42 | +0.129% | +0.452% | 25 |

## Realised volatility on the same trades

Replacing India VIX with NIFTY realised volatility throughout changed the classification of 13 of 58 expiries. The trades and their returns remain fixed.

| Regime | Stock cycles | Expiries | Mean | Median | Positive expiries |
|---|---:|---:|---:|---:|---:|
| Sideways, calm | 1,797 | 10 | +1.096% | +0.888% | 8 |
| Choppy, volatile | 1,505 | 9 | +0.116% | +0.079% | 5 |
| Trending, calm | 1,220 | 7 | +1.026% | +1.214% | 6 |
| Breakout, volatile | 1,892 | 11 | -1.199% | -0.355% | 4 |
| Unclear | 3,748 | 21 | -0.404% | +0.005% | 11 |
| Not available | 0 | 0 | — | — | — |
| All | 10,162 | 58 | -0.043% | +0.339% | 34 |

## Method and coverage

- The local NSE stock and call archive covers 2021-12-13 through 2026-12-11 across 1,241 loaded sessions. Daily classifications by session were HIGH_VOL_BREAKOUT (219), HIGH_VOL_MEAN_REVERTING (136), LOW_VOL_RANGE (219), LOW_VOL_TREND (214), MISSING (6), TRANSITIONAL (447).
- Each signal uses the prior trading close and up to 260 calendar days of NIFTY OHLC. Volatility uses the aligned India VIX window or the realised-volatility fallback. Expiries by source were india_vix (53), nifty_realised_vol (5).
- Fill at the last trading close on or before the 30-day target. Days held by expiry were 30 (42), 31 (3), 32 (12), 33 (1). Expiries without a full window or settlement session were 2021-12-30, 2023-06-29.
- Select the nearest quoted strike to 2% above decision spot within the 0–25% band, breaking ties upward. Require a positive fill close and volume on that same contract. Calculate 100 × (premium − max(expiry stock close − strike, 0)) ÷ fill-day stock close.
- Excluded stock windows by first reason were identity change or adjustment screen (35), missing expiry close (14), missing fill or zero volume (1,222), no eligible decision strike (1,508).
- Each stock contributes a per-share return, including dates before the archive recorded lot sizes. Actual lot affordability is outside this test.
- Daily closes approximate fills. Fees, spreads, depth, slippage and dividends are omitted. The adjustment screen checks ISIN changes and large price discontinuities and can miss corporate actions. Cycles may overlap. Stocks share market shocks, so the number of expiries limits inference.
- This study tests a single strike rule. Collar performance, alternative strikes, portfolio drawdowns and out-of-sample performance remain untested. Strategy guidance stays disabled.

## Reproduction

Run `.venv/Scripts/python -m app.terminal.regime_backtest` from backend with the local read-only archive configured. The CLI also accepts saved Yahoo Finance chart responses through `--nifty` and `--vix`.

- [^NSEI](https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?period1=1609459200&period2=1797033600&interval=1d) SHA-256 `3464a705d52d2587876cad75ad2ff4a4cc141032c4d74024a0cc4f4b0791a8e6`
- [^INDIAVIX](https://query1.finance.yahoo.com/v8/finance/chart/%5EINDIAVIX?period1=1609459200&period2=1797033600&interval=1d) SHA-256 `429b62e20bd6460b333709e871aec4b2ebae21b4f6983b6df8da8cbddac1824b`
