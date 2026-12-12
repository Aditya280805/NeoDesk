# Execution plan for Codex: Covered-call finder, market mode, Opportunities page

> **For Codex:** do the tasks in order. Each task is test-first: write the failing test, run it, implement, run it again, then commit. Don't start a task until the one before it is green. Paths are relative to `neo-trading-terminal/`.
> **Save this file first** as `neo-trading-terminal/docs/superpowers/plans/2026-12-12-covered-call-finder-and-market-mode.md` and commit it on its own.

## Context

The user wants an AI agent that **identifies, evaluates and ranks the best-yielding covered calls** across all NSE stock option contracts. Later it extends to collars and other strategies. It also needs a **market mode** (trending / ranging / volatile) that says which strategy suits today. On top of that, the website needs a clearer layout: a new **Opportunities** page holds the finder.

Much of this already exists and must be **reused, not rewritten**:
- `backend/app/terminal/fno_covered_call.py`: `covered_call_candidates()` builds candidates and flags (stale, wide spread, ban, bid size) plus `covered_call_returns()`. It currently skips ITM strikes and ranks by yield only.
- `fno_live_rankings.py` (`snapshot()`, `page()`), `fno_ranking.py` (`run_covered_call()` saved runs), `fno_strategy_store.py` (`RETURN_METRICS`, SQL sort), `fno_ranking_read.py` (`ReturnSort`, `METRICS`, `RankingQuery`, `RankingQuestion.ranking_query()`, `query_saved_rankings()`).
- `fno_ranking_answer.py`: `ranking_answer()` writes the reply from tool rows only. This is the existing **anti-hallucination guard**.
- `options_agent.py: covered_call_rankings()` is the agent entry point. `routers/fno_strategies.py: GET /fno-strategies/{key}/yields` is the HTTP route.
- `quant_pricing.py`: `black76()` returns `delta_forward`; `implied_volatility()` does bisection.
- `quant_technical.py`: `technical_regime(bars, vix_history=...)` + `classify_regime()`. TA-Lib 0.6.8 is in `requirements.txt` and works in `backend/.venv`.
- `holding_strategy_fit.py: eligible_holdings(snapshot)` gives verified NSE holdings `[(symbol, qty)]`.
- `market.py: MarketService.history(identifier, 'D', days)` gives daily bars (≤540 days).
- The risk-free rate comes from `config.options_risk_free_rate_percent` (see `options_agent.py:65`).
- Frontend: `components/CoveredCalls.tsx`, `HoldingFitPanel.tsx`, `WhatIfRiskPanel.tsx`, `AskAiLink.tsx`, `Layout.tsx` (`routes` / `routeGroups`), `pages/strategies.tsx` (tab toolbar).

Known gaps: no puts are collected (`fno_universe.py:64`, `fno_collector.py:169` take CE only). There is no earnings or dividend data source. India VIX isn't seeded in `market.py` (it may exist in the Kotak catalogue).

## Revision 2: review corrections (verified against code, these override the tasks below)

| # | Correction | Verified in code |
|---|---|---|
| R1 | **Holdings mode uses `free_shares`, never total shares.** `lots_coverable = additional_lots` from the positions report. If coverage is unknown, `lots_coverable=None` + reason `coverage_unknown` (row excluded from holdings view). | `fno_positions.py:158` computes `free_shares` / `additional_lots` after existing short calls |
| R2 | **No new MCP tool for market mode.** The MCP capability allows exactly one tool per scope (`options_mcp.py:68-73`: `ranking` → `RANKING_TOOL` only). Market mode is **embedded in the ranking tool's response** as a `market_mode` block. Don't add a `get_market_mode` tool. | `options_mcp.py:73` `allowed_tools = frozenset([names[self.scope]])` |
| R3 | **Keep the Positions view.** `CoveredCalls.tsx` has a Yields / **Positions** tab (short-call coverage, buyback). It moves to Opportunities as a 4th tab, "My short calls". Don't delete it. | `CoveredCalls.tsx:88-96`, `PositionView` |
| R4 | **Near-expiry contracts must not dominate.** `min_days` filter, **default 7**. Add a second sort, `risk_adjusted_yield = annualized_yield_pct × (1 − prob_called) × liquidity_score/100` (null if any input is null). Default sort stays annualised yield (the user's brief), with "Risk-adjusted" one click away. | Annualising 1–3 day premiums inflates yield |
| R5 | **`mwpl_unknown` is blocking by default.** `published_mwpl_status(None)` returns `"unknown"`, so the flag is `mwpl_unknown`. Add `mwpl_banned` and `mwpl_unknown` to `BLOCKING_FLAGS`. `bid_size_unverified` stays soft but is shown as a warning badge. Document this rule in `METRICS` / the UI legend. | `quant_compliance.py:7-10` |
| R6 | **The eval runner can't replay ranking cases.** `options_evals.replay()` only handles chain-snapshot cases (`ratio`, `answer_patterns`). Add a dedicated `ranking` replay mode: fixture `evals/fixtures/ranking_run.json` (a saved run) + `evals/ranking_cases.json` (`question` → expected `RankingQuery` fields + answer patterns). It runs `RankingQuestion.ranking_query()` + `ranking_answer()` + `assert_numbers_grounded()` offline. CLI: `python -m app.terminal.options_evals --mode ranking-replay`. | `options_evals.py:45-97` |
| R7 | **Validate before recommending.** Task 3.4 (regime backtest) runs **before** Tasks 3.2–3.3 publish any strategy fit. Until it's validated, the banner shows the regime and metrics only, with fit text "Not yet validated". `STRATEGY_FIT` gets a `validated: bool` field, set from the 3.4 results by the user's decision. | Plan order |
| R8 | **Percent units are consistent.** All `*_pct` fields are ×100 (collar `floor_pct`, `cap_pct` included). Collar `max_loss_pct = −floor_pct` when the floor is below 0. Filter `max_loss_pct ≤ X` with X in percent. | Collar formulas in 4.2 |
| R9 | **Disclose the monitored universe.** The collector covers at most 3000 subscriptions, the nearest 2 expiries, and call strikes from spot to 1.15×spot (`fno_universe.py:56-82`). Coverage gains `universe: {budget, expiries:2, strike_band:"spot..+15%", symbols_covered, contracts_covered}`. The Opportunities footer shows "Monitoring N contracts across M stocks (nearest 2 expiries, strikes up to +15%)". Phase 4 puts share the same budget, so state the call-coverage reduction in the UI. ITM calls are out of scope for v1 (already excluded). | `fno_universe.py:56` |

### Phase 0: blockers and regression baseline (do first)
1. Run the full backend + frontend test suites and record the baseline pass/fail in the plan doc. Don't start Phase 1 on a red baseline without noting the existing failures.
2. Add regression tests that lock current behaviour before changing it:
   - `covered_call_candidates` output keys and flags for the existing fixtures
   - the `/fno-strategies/covered_call/yields` default response shape
   - the `CoveredCalls.tsx` Positions tab exists (source test)
   - the MCP `ranking` scope allows exactly `RANKING_TOOL`
3. Add the R6 ranking-replay eval mode with 6 baseline cases on the *current* behaviour, so later changes show up as diffs.
**Commit:** `test: regression baseline for covered-call ranking, positions and ranking evals`

#### Phase 0 results, 12 December 2026

After Phase 0, backend pytest passed 984 tests with zero failures and 12 skips. All 12 require a disposable PostgreSQL database. The rerun used `-rs -p no:cacheprovider` to show skip reasons and avoid local cache write errors.

At code revision `1c32e10`, backend pytest recorded 980 passed, 12 skipped and two pytest cache warnings. Frontend tests recorded 110 passed. Both suites had zero failures.

The deployed route in the source tree is `/api/options-platform/strategies/covered_call/yields`. Its regression test uses the real router and paging logic with synthetic data. The current default is gross premium yield, with flagged rows hidden. The six ranking cases cover the default, both annualization spellings, if-called and assignment wording, and an explicit sort and symbol override.

Run `.venv\Scripts\python -m app.terminal.options_evals --mode ranking-replay` from backend. Both the ranking replay and default offline replay passed 6/6. These runs use local fixtures. The holdings and days chat check depends on Phase 1 filters and the Phase 2 table.

Frontend tests passed 111/111 with the Positions check. Lint passed. Next.js 16.4.1 stopped the first build with a security advisory. The same build passed on retry. The dependency advisory remains open.

## Harness rules (apply to EVERY task; reviewers check these)

| # | Rule | How it's enforced |
|---|---|---|
| H1 | Code calculates, the AI only explains | All numbers come from Python functions. The LLM never computes. New agent tools return structured rows. |
| H2 | Validate inputs, exclude with a reason | Every dropped contract increments a named counter in `exclusions`. Nothing disappears silently. |
| H3 | Validate outputs | The reply text is built or checked from tool rows (`fno_ranking_answer.py` pattern). A test asserts every number in the reply appears in the tool result. |
| H4 | Tests + evals | Pytest with hand-worked numbers for every formula. Add eval cases to `backend/evals/options_cases.json` and run them offline with `python -m app.terminal.options_evals`. |
| H5 | Traceable runs | Every result carries `input_cutoff`, `calculator_version`, `coverage`, `exclusion_counts` and its data `source`. Agent calls are logged through `agent_logging.py` (no change needed if you route through existing tool paths). |
| H6 | Honest "unknown" | When data is missing (no VIX, no earnings feed), return `null` + a reason, never a guess. |

**Commands** (from `neo-trading-terminal/backend` unless noted):
- Tests: `.venv\Scripts\python -m pytest tests -q`
- One file: `.venv\Scripts\python -m pytest tests/test_fno_covered_call.py -q`
- Evals: `.venv\Scripts\python -m app.terminal.options_evals`
- Frontend (from `frontend`): `npm test`, `npm run lint`, `npm run build`

---

## PHASE 1: Covered-call finder (identify → evaluate → rank)

### Task 1.1: Risk facts per candidate (evaluate)

**File:** `backend/app/terminal/fno_covered_call.py`

Add a pure function:
```python
def covered_call_risk(spot, bid, ask, strike, days, rate_percent):
    """Returns dict of strings or None. No I/O."""
```
- `tau = days / 365`. If `days <= 0`, every field is `None` and `reason='expiring_today'`.
- `premium = mid = (bid+ask)/2` when both are valid and ask ≥ bid; otherwise `bid`. Record `iv_price_basis` as `'mid'` or `'bid'`.
- `forward = spot × exp(r × tau)`, where `r = rate_percent / 100` (no dividend adjustment; note it in `limitations`).
- `iv = implied_volatility(premium, forward, strike, tau, r, 'CALL')`. `None` means the field is `None` with `iv_reason='no_iv_solution'`.
- With iv: `g = black76(forward, strike, tau, iv, r, 'CALL')`.
  - `delta = g['delta_forward']`
  - `prob_called = N(d2)`. Add a small helper `_d2()` reusing the same maths, or compute it inline with `quant_pricing._cdf`.
- `breakeven = spot − bid`
- `downside_cushion_pct = bid / spot × 100` (how far the stock can fall before the position loses at expiry)
- `upside_to_strike_pct = (strike − spot) / spot × 100`
- `liquidity_score` (0–100) = `100 × (1 − min(spread_ratio / SPREAD_LIMIT, 1))`, with `None` when there's no spread.
- If `rate_percent` is None: IV, delta and prob_called are `None` with `reason='risk_free_rate_unconfigured'` (H6).
- Return every number as `str` (same convention as `covered_call_returns`).

Call it inside `covered_call_candidates()` and merge the result into `metrics`. Add a `rate_percent=None` parameter to `covered_call_candidates`, and pass it through from `fno_ranking.run_covered_call()` and `fno_live_rankings.snapshot()`. Read the rate from config: thread it as an argument and don't read env inside the pure function.

Add `"earnings_in_window": None, "earnings_reason": "no_corporate_calendar_source"` to metrics (H6; a data source comes later).

**Tests (write first):** `backend/tests/test_fno_covered_call.py`
- Hand-worked case: spot 1000, strike 1050, bid 20, ask 22, days 30, rate 6.5. Check that `iv` round-trips: `black76(forward, 1050, tau, iv, r)['price'] ≈ 21` within 1e-6. Check `0 < delta < 0.5`, `breakeven == '980'` and `downside_cushion_pct == '2'`.
- `rate_percent=None` gives `iv is None` and the reason is set.
- `days=0` gives all `None`.
- A crossed quote uses the bid basis.
- An existing candidate test still passes and now contains the new keys.

**Commit:** `feat: add IV, delta, called-probability and cushion to covered-call candidates`

### Task 1.2: Identify: hard filters and a liquid-only default

**Files:** `fno_covered_call.py`, `fno_live_rankings.py`, `fno_strategy_store.py`

- The existing flags stay. Define `BLOCKING_FLAGS = {"mwpl_banned", "spot_unavailable", "spot_stale", "call_stale", "call_unavailable", "no_usable_bid", "crossed_quote", "bid_size_shortfall"}`. Use the exact strings the code already produces; check `published_mwpl_status` values.
- `wide_spread` and `bid_size_unverified` remain **soft** flags: shown, not blocking.
- Add `row["blocked"] = bool(set(flags) & BLOCKING_FLAGS)`.
- In `fno_live_rankings.page()` and the SQL in `fno_strategy_store.read_completed_page()`, `include_flagged=False` now hides **blocked** rows only. Soft-flagged rows stay visible with badges. Keep ordering: blocked rows last.
- Coverage gains `blocked` and `soft_flagged` counts (H2, H5).
- Bump `calculator_version` for `covered_call` in a new migration `backend/app/terminal/fno_migrations/005_covered_call_risk.sql`: `UPDATE fno.strategy_definitions SET calculator_version = 'covered_call.2' WHERE strategy_key='covered_call';`. Follow the format of 003; check how migrations are applied in `fno_store.py`.

**Tests:** a banned or stale candidate is blocked. A wide spread is not blocked but flagged. `page(include_flagged=False)` returns soft-flagged rows. Coverage counts add up: `ranked + soft_flagged + blocked == candidates`.

**Commit:** `feat: separate blocking and soft covered-call flags`

### Task 1.3: Rank: best-yielding first, risk facts as filters

**Files:** `fno_ranking_read.py`, `fno_live_rankings.py`, `fno_strategy_store.py`, `routers/fno_strategies.py`

- Default `sort_by` becomes `"annualized_yield_pct"` (best-yielding). Add `"downside_cushion_pct"` and `"prob_called"` to `ReturnSort`, `METRICS` (label + formula text) and `RETURN_METRICS`. `prob_called` sorts **ascending**: add `ASCENDING = {"prob_called"}` and handle it in `page()` and the SQL `ORDER BY`.
- New optional filters on `RankingQuery` and the `/yields` route:
  - `max_days: int|None` (1–365)
  - `min_cushion_pct: Decimal|None`
  - `max_prob_called: Decimal|None` (0–1)
  - `min_liquidity: int|None` (0–100)
  - `holdings_only: bool = False`
  
  Apply them in `page()` (live) and in the SQL `WHERE` (saved) using `metrics->>'…'` casts. A row with `None` for a filtered field is **excluded** from that filtered view and counted in `filter_exclusions` (H2).
- `RankingQuestion.ranking_query()` maps phrases deterministically (no LLM):
  - "under N days" sets `max_days`
  - "my holdings", "I own" or "owned" sets `holdings_only=True`
  - "safe" or "cushion" sorts by cushion
  - "less likely to be called" or "won't get called" sorts by `prob_called`
  
  Keep the existing annualised / if-called mappings.
- `holdings_only` (**see R1**): the route reuses the positions report from `fno_positions.py`, the same source as the existing Positions tab. Each row gets `held_shares`, `free_shares` and `lots_coverable = additional_lots`. Rows with `lots_coverable` of 0 or None are excluded with reasons `insufficient_free_shares` / `coverage_unknown`.
- Add `min_days` (default 7, see R4) and the `risk_adjusted_yield` sort (R4).

**Tests:** default sort is annualised. `prob_called` sorts ascending. Each filter works, and `None` values are excluded and counted. Phrase mapping table test (10+ phrases). `holdings_only` with a fake snapshot keeps only held symbols and computes `lots_coverable`.

**Commit:** `feat: rank covered calls by annualised yield with risk filters and holdings mode`

### Task 1.4: Agent tool + output guard (harness)

**Files:** `fno_ranking_answer.py`, `options_agent.py`, `options_mcp.py` (if the ranking tool schema lives there; grep `RANKING_TOOL`), `backend/evals/options_cases.json`

- Extend `ranking_answer()` so the top 5 rows show: stock, strike, expiry, annualised yield, cushion, prob_called, IV and liquidity, plus the active filters and coverage (`ranked / blocked / filter_exclusions`). Every number is **formatted from the row**; no new arithmetic except formatting.
- Add `assert_numbers_grounded(answer: str, result: dict) -> list[str]`. It extracts every number from the answer and returns any that don't appear in the result rows or coverage (after rounding to the same decimals). Use it in tests, and log a warning in `covered_call_rankings()` if it ever returns anything (H3).
- Update the tool schema and description so the LLM agent can pass the new filters.
- **Evals (H4):** add 6 cases to `options_cases.json`, following the existing case shape:
  1. "best covered calls" → sorted by annualised yield
  2. "best covered calls under 30 days" → `max_days=30`
  3. "covered calls on my holdings" → `holdings_only`
  4. "safest covered calls" → cushion sort
  5. "calls least likely to be called away" → `prob_called` sort
  6. "covered calls on RELIANCE" → underlying filter

**Tests:** `test_fno_ranking_agent.py` checks that the answer for a fixture result passes `assert_numbers_grounded` with an empty list. A tampered answer with an invented number is caught. The eval runner passes offline.

**Commit:** `feat: covered-call agent filters and grounded-number answer guard`

---

## PHASE 2: Opportunities page + menu cleanup

### Task 2.1: Menu

**File:** `frontend/src/components/Layout.tsx`

Replace `routes` / `routeGroups` with:
```
Markets:     Overview /  · Stocks /stocks/ · Indices & F&O /indices/ · Option chain /options/
Strategies:  Opportunities /opportunities/ (icon: Target or TrendingUp) · Strategy lab /strategies/
AI:          AI chat /options-chat/
Account:     Portfolio /trading/ (label was "Current Portfolio") · Connections /connections/
```
Remove "Options workspace" from the menu, but keep `/options-platform/` working: it becomes a Strategy lab tab (Task 2.3).

**Test:** update `frontend/tests/layout-shell.test.cjs`. Assert the four group labels, the `/opportunities/` link, and that `options-platform` isn't in the menu.

### Task 2.2: Opportunities page

**New files:** `frontend/src/pages/opportunities.tsx`, `frontend/src/components/opportunities/MarketModeBanner.tsx` (placeholder until Phase 3: shows "Market mode: not available yet"), `frontend/src/components/opportunities/OpportunityDrawer.tsx`, `frontend/src/lib/opportunities.ts` (query-string builder + types; pure, so it's testable).

Layout, top to bottom (one page, one job):
```
[MarketModeBanner]                                   ← status
[Whole market] [My holdings] [Collars · soon(disabled)]  ← tabs
Filters: Expiry ≤ [7|14|30|45|60] days · Min cushion % · Max called-chance · Liquid only ☐ · Show blocked ☐
Table: Stock | Strike | Expiry | Days | Yield/yr ▼ | Cushion | Called-chance | IV | Liquidity | Flags
       each row: [Ask AI] (AskAiLink with row context) [What-if] [Backtest]
Footer: coverage line "Ranked 412 · Blocked 88 · Filtered 30 · Data as of 10:42 IST"
Row click → OpportunityDrawer (right side): all metrics, formula text from metric_definitions, flags explained, legs
```
- Reuse `CoveredCalls.tsx` fetching logic. Move its table into the page (or refactor `CoveredCalls` to accept props). Don't duplicate API code; put shared helpers in `lib/opportunities.ts`.
- The "My holdings" tab calls `/yields?holdings_only=true` and shows `held_shares` and `lots_coverable` columns. Put `HoldingFitPanel` under it as "History on your holdings" (LIVE mode only, as today).
- What-if opens `WhatIfRiskPanel` in the drawer. Backtest calls the existing strategy-draft flow (see `StrategyDraftCard` / `lib/strategyDraft.ts`).
- Empty and error states: "No ranking yet. The collector runs during market hours", and a stale banner when `ranking_state` is stale or market_closed.

**Tests:** `frontend/tests/opportunities.test.cjs`. The query builder gives the correct params for each filter and tab. A source check that the page renders `MarketModeBanner`, the tabs and `AskAiLink`.

### Task 2.3: Strategy lab cleanup

**File:** `frontend/src/pages/strategies.tsx`
- Remove the "Covered Calls" tab and `HoldingFitPanel` from here (they moved). Add a tab "Advanced" that renders `components/options-platform/Workspace`.
- Tabs end up as: Strategy builder · My backtests · Watches · Moving-average backtests · Advanced.

**Verify:** `npm test`, `npm run lint`, `npm run build`. Run the app and check the menu, the Opportunities tabs and filters, the drawer, Ask AI context, and Strategy lab → Advanced.

**Commit:** `feat: Opportunities page and grouped navigation`

---

## PHASE 3: Market mode

### Task 3.1: Market regime service

**New file:** `backend/app/terminal/market_regime.py`
```python
STRATEGY_FIT = {
  'LOW_VOL_RANGE':           dict(label='Sideways, calm',     fit='covered_call', note='Premium selling suits range-bound, calm markets.'),
  'HIGH_VOL_MEAN_REVERTING': dict(label='Choppy, volatile',   fit='collar',       note='Rich premium but big swings; protect downside.'),
  'LOW_VOL_TREND':           dict(label='Trending, calm',     fit='covered_call_far_otm', note='Sell farther OTM strikes so the trend is not capped.'),
  'HIGH_VOL_BREAKOUT':       dict(label='Breakout, volatile', fit='wait_or_collar', note='Large moves likely; avoid capping or add protection.'),
  'TRANSITIONAL':            dict(label='Unclear',            fit='covered_call_caution', note='No clear regime; size down.'),
  'UNAVAILABLE':             dict(label='Not available',      fit=None, note='Insufficient data.'),
}
def market_mode(bars, vix_bars=None) -> dict
def stock_mode(bars) -> dict
```
- `market_mode`: use NIFTY daily bars (`nse_cm|26000`, 260 days) and India VIX daily closes when available. Look up the VIX instrument by searching the catalogue for "INDIA VIX". If it isn't found, `vix_source=None`. Call `technical_regime(bars, vix_history=closes_aligned)`.
- **VIX fallback (H6):** when there's no VIX, compute a 20-day z-score of NIFTY 20-day realised volatility (annualised stdev of log returns). Call `classify_regime(adx, z_realised, pct, …)` directly and set `vol_source='nifty_realised_vol'`. Report which source was used.
- Return `{regime, label, fit, note, metrics:{adx14, vix_or_rv_z, bb_pct}, vol_source, as_of, calculator_version:'market_mode.1', unavailable_reasons}`.
- `stock_mode`: the same thing per stock with realised-vol z only, cached per symbol per day.
- Cache: one result per IST day in memory, plus persist to the SQLite `store.py` (simple table `market_mode(day, payload_json)`). Follow `store.py` table-creation patterns.

**Tests:** `backend/tests/test_market_regime.py`
- Synthetic series:
  - a steady uptrend with low noise gives `LOW_VOL_TREND`
  - a flat sine with low noise gives `LOW_VOL_RANGE`
  - a calm series followed by a volatility spike gives a `HIGH_VOL_*` regime
- No VIX gives `vol_source='nifty_realised_vol'`. Too few bars gives `UNAVAILABLE` + reasons.
- The `STRATEGY_FIT` keys cover every `classify_regime` output (loop over all the return strings).

**Commit:** `feat: daily market mode with strategy fit mapping`

### Task 3.2: Route, agent tool, ranking badge

- `GET /market/mode` in `routers/market.py` returns the `market_mode` payload.
- Ranking rows gain `stock_regime` and `stock_regime_label` (computed in the route layer for the visible page only, to bound the cost: at most `limit` symbols, from cache).
- Agent (**see R2**): do NOT register a new tool. The ranking tool response gains a `market_mode` block. `ranking_answer()` prepends one line, e.g. "Market mode: Sideways, calm. Covered calls fit (source: India VIX)", taken from the payload (H3: it's included in `assert_numbers_grounded`'s allowed numbers).
- Eval case: "is today good for covered calls?" → calls `get_market_mode` and the answer cites the fit.

**Tests:** route test with a monkeypatched `MarketService.history`, the answer-line test, the grounded-number test.

### Task 3.3: Banner + Overview chip (frontend)

- `MarketModeBanner.tsx` fetches `/market/mode` and shows the label, fit, note and source, with a colour by fit.
- Add a small chip version at the top of `pages/index.tsx` (Overview) that links to `/opportunities/`.
- Opportunities table gains a "Mode" column badge.
- When fit is `collar` or `wait_or_collar`, the banner says "Collars suit today; collar ranking coming soon".

**Tests:** frontend test for banner text per fit. Run the app: the banner renders on both pages.

**Commit:** `feat: market mode banner and per-stock regime badges`

### Task 3.4: Does the mapping help? (validation, not a product feature)

- Script `backend/app/terminal/regime_backtest.py` (CLI). Over the local NSE archive (`nse_archive_history.py`), compute each day's regime from NIFTY. Then compare the average 30-day covered-call overlay result (reuse `holding_strategy_fit.overlay` / `fit_one`) by regime.
- Output a table to `docs/superpowers/specs/2026-12-regime-validation.md`. No change to the product unless the user decides.

---

## PHASE 4: Collars (data first)

### Task 4.1: Collect puts
- `fno_universe.py:64`: include `option_type in ("CE","PE")` in the priority queue, keeping the subscription budget (puts take ½ of each symbol's slots, at strikes ≤ spot).
- `fno_collector.py:169`: let coverage count puts separately.
- `nse_archive_history.py`: emit PUT contract rows (the EOD parser `nse_eod_options.py` already reads PE).
- **Tests:** universe selection includes puts within budget. The archive emits put rows.

### Task 4.2: Collar candidates and ranking
- New `fno_collar.py: collar_candidates(instruments, …)`. For each covered-call candidate, pair puts with the same underlying and same expiry, with put strike ≤ spot.
- Metrics:
  - `net_credit = call_bid − put_ask`
  - `floor_pct = (put_strike − spot + net_credit)/spot`
  - `cap_pct = (call_strike − spot + net_credit)/spot`
  - `annualized_net_yield`
- Use the same blocking flags as calls, plus `put_*` flags.
- Rank by `annualized_net_yield`, and filter by `max_loss_pct` (the floor).
- Register a strategy definition `collar` (migration 006). Reuse the `fno_live_rankings` / `page` pattern, generalised by `strategy_key`.
- Enable the Collars tab on Opportunities.
- **Harness:** both legs share an expiry (assert). The same guard and evals pattern as Task 1.4.

---

## Revised execution order
0 → Phase 0 baseline · 1 → Phase 1 (with R1, R4, R5, R6) · 2 → Phase 2 (with R3, R9) · 3A → Task 3.1 + **3.4 validation** · 3B → Tasks 3.2–3.3 (fit text only for validated regimes, R7) · 4 → Phase 4 (with R8, R9)

## Definition of done (each phase)
- All pytest + frontend tests pass, plus lint and build.
- `options_evals` passes offline, including the new cases.
- Manual check in the running app: ask the AI chat "best covered calls under 30 days on my holdings". Every number in the reply appears in the Opportunities table for the same filters.
- No silent drops: coverage numbers add up on screen.

## Debugging handoff (back in Claude Code)
When something fails in Codex, bring back the failing test name and output, or the browser error, plus the task number. Claude will reproduce it with the same commands above and use the harness outputs (`coverage`, `exclusion_counts`, `unavailable_reasons`, `assert_numbers_grounded`) to locate the fault.
