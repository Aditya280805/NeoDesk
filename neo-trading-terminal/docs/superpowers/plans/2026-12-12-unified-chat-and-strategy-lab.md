# Unified chat redesign and Strategy Lab plan (2026-12-12)

## 1. Roadmap status

| # | Roadmap item | Status |
|---|---|---|
| 1 | "Ask AI" contextual buttons with pinned specialist | **Done.** Commit `c1269ff`, pushed |
| — | Greeks / IV from live data (Indian-Option-MCP maths) | **Done, not committed.** Same-expiry future, then parity, plus a configured rate (`live_surface_inputs.py`) |
| — | Max pain, PCR, OI walls, IV skew (25-delta RR/butterfly), gamma proxy | **Already existed** (`quant_microstructure.py`, `quant_surface.py`) |
| — | Expected move (1σ / 1.645σ / 1.96σ) | Not started. Small: F·σ·√T on the live surface |
| — | Multi-leg payoff and breakevens | **Partial.** `spread_payoff` covers only bull call and bear put debit spreads |
| 2 | Agent drafts a strategy, user runs the backtest | **Done.** Commits `4db9680`, `226a526` (NSE archive) |
| 3 | Holding strategy-fit (covered call / collar on what you own) | **Done.** Commit `30cc453`: on-demand (Strategy Lab → Covered Calls) covered-call overlay history per verified holding from the NSE archive. Collars need puts (not in the archive); no nightly job or MCP tool yet |
| 4 | Pre-trade what-if risk | **Done.** Commit `188f4e7` (also verified token-matched holdings for live concentration) |
| 5 | Compare backtests and tweak-and-rerun | **Done.** Commit `b8fc58b`: Strategy Lab → My backtests. `GET /options-platform/backtests/compare` gives side-by-side figures and code-computed differences (no winner picked); draft runs now keep their rules, and Tweak & rerun offers one-setting changes as a new draft card |
| 6 | Monitoring, then alert explanation | **Done.** End-of-day watches in Strategy Lab → Watches, checked against the NSE daily archive (user chose EOD; the F&O collector is not running and DATABASE_URL is unset, so live builder-rule checks cannot fire). Alerts carry a code-written explanation and a Backtest link; unread count on the tab |
| 7 | Engine limits (replay longer than 7 days, more backtest kinds) | **In progress.** Rolling covered call (`929284b`), bull call spreads (`6758b07`). Builder replay over the 5-year NSE daily archive (uncommitted). Still to do: short put and collars, blocked until put prices are imported |

That's roughly 2 of 7 roadmap items done, plus most of the maths port. Everything about strategies (items 2–7) remains.

## 2. Phase A: unified chat redesign (done: commit `73776df`)

**Problems seen today.**
- Markdown tables render as raw `| … |` text, because `FormattedAnswer` has no table support.
- A large market-context form, a monitoring toggle and the risk-policy settings sit above the chat.
- The evidence column competes with the conversation.
- There's no chat history: specialist threads live only in page state, and ranking, analytics and clarify turns are never stored.

**Layout** (one chat, no mode picker; the router already picks the specialist):
- **Centre:** one conversation column, about 760px wide.
  - The welcome state offers suggestion chips.
  - The composer is pinned at the bottom.
  - A small **context chip** ("NIFTY · NSE F&O · nearest ▾") replaces the context form. It opens a popover for underlying, exchange, expiry and refresh.
- **Answers:**
  - Real markdown: tables, headings, lists and code.
  - A small specialist badge (Options, Portfolio, Risk, Rankings, Analytics, Report).
  - A folded **Evidence** section per answer holding today's snapshot, portfolio or risk panels. Risk-policy settings move inside the risk evidence.
- **Right rail: chat history.**
  - New chat, search, and chats grouped Today / Yesterday / Earlier.
  - Each title comes from the first question, with topic chips.
  - Rename and delete actions. The rail collapses below 1280px and becomes a drawer on mobile.

**Backend.**
- New tables `chat_sessions` (id, user_id, title, created_at, updated_at, deleted_at) and `chat_session_turns` (session_id, seq, question, scope, agent_id, answer, citations JSON, specialist conversation_id, created_at), owner-scoped.
- `UnifiedChatRequest.session_id`. Every successful answer appends a turn, whatever the scope.
- Resuming a session rebuilds `specialist_threads` from its turns, so follow-ups continue in the right specialist thread.
- Endpoints `GET /chat-sessions`, `GET /chat-sessions/{id}`, `PATCH` (rename) and `DELETE` (soft delete). Evidence is replayed from existing records by ID.

**Frontend.**
- Split the 1,080-line `options-chat.tsx` into `ChatHistoryRail`, `ChatThread`, `AnswerCard` (markdown and evidence), `ContextChip` and `Composer`.
- Add a small dependency-free markdown table renderer, or `react-markdown` with `remark-gfm`. No raw HTML either way.

**Tests.**
- Session ownership and isolation.
- Thread restore.
- Turns are persisted for every scope.
- Markdown table rendering.
- Existing specialist and analytics tests updated.
- Browser check of a new chat, a resumed chat and the mobile drawer.

## 3. Phase B: strategies from Indian-Option-MCP

**What the repo actually offers** (MIT licence; keep the notice on ported code):
- 34 leg templates (`src/engine/strategy-builder.ts`), defined as ATM plus strike-step offsets.
- Their max profit, loss and breakeven are fixed text strings, not computed values.
- Missing premiums default to 0.
- "Calendars" use one expiry, so they aren't real calendars.
- Pricing is Black-Scholes, unlike our Black-76.
- Data comes from NSE website scraping with cookie and User-Agent rotation.
- There's no backtesting.

**What we take.**
- The template catalogue only (leg shapes). The maths and data stay ours.

**Build.**
1. `options_strategy_templates.py` holds about 25 single-expiry templates:
   - Directional: long/short call/put, bull/bear call/put spreads.
   - Volatility: straddles, strangles, strap, strip, guts.
   - Wings: iron condor/butterfly and reverse, call/put butterflies, condors.
   - Ratio: ratio and back spreads, jade lizard.
   - Stock-paired: covered call, protective put, collar.
   - Box spread.

   Calendars and diagonals wait for two-expiry chain capture. Templates resolve to real chain strikes and quotes and reject missing premiums instead of using 0.
2. `options_payoff.py` gives exact expiry payoff for any legs, including stock:
   - Net debit/credit.
   - Max profit and loss, flagging unbounded ends by slope.
   - Exact breakevens from the piecewise-linear roots.
   - A payoff curve.
   - Per-lot INR using the catalogue lot size.
   - Costs from `indian_charges`.
   - Probability of profit from a lognormal on our Black-76 forward and IV (labelled as a model).

   This replaces the two-template `spread_payoff`.
3. A read-only analytics tool, `build_strategy_payoff`. The chat answers "show me an iron condor on NIFTY this expiry" with a **payoff card** (chart, max P/L, breakevens, POP, assumptions). The candidate proposals extend beyond the two debit spreads.
4. A Strategy Lab template picker uses the same engine, with an "Ask AI" link on each card.

**Not taken.**
- NSE scraping: Kotak plus the existing NSE end-of-day archive stays primary.
- SPAN margin: needs official SPAN files.
- Kelly sizing: it reads as personal advice.

## 4. Remaining roadmap after A and B
- Item 2: strategy draft to user-run backtest (uses the templates).
- Item 7: more backtest kinds per template.
- Item 4: what-if risk.
- Item 3: holding fit.
- Item 5: compare.
- Item 6: monitoring.

## Suggested order
1. Commit the Greeks work.
2. Phase A (chat redesign and history).
3. Phase B steps 1–3 (templates, payoff engine, payoff card in chat).
4. Strategy Lab picker.
5. Roadmap items 2 and 7, then 4, 3, 5 and 6.


**Payoff lab (uncommitted):** general multi-leg payoff engine, 23 templates priced from the live chain, chance of profit and ±1σ expected move (closes the expected-move item).
