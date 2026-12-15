# Mentor meeting guide: NeoDesk AI agents (15 Dec 2026)

## 1. The one-line pitch
"NeoDesk is my trading website, connected to my Kotak account. It has AI assistants that read my
portfolio and NSE options data and explain them in plain English. They are read-only: they can't
place trades. Every number they give comes from real data, not from the AI guessing."

## 2. Where we started vs where we are now

| Before (October) | Now (December) |
|---|---|
| A trading terminal with a Kotak login, a portfolio page and manual orders. No AI. | The same terminal plus a team of AI assistants, each with its own job. |
| First chat (26 Oct): one assistant that could only read the option chain. | One unified chat (29 Oct onward): it reads your question and sends it to the right specialist. |
| Answers were long and technical. | Plain-English answers, saved chat history, a redesigned chat screen. |
| The AI could in theory make up a number. | A "grounded-number guard": every number in an answer must come from a data snapshot, or the answer is rejected. |
| Live data only. | 5 years of NSE daily archive data, for backtests and replays. |
| No opinion on the market. | A daily "market mode" (regime) banner, plus a regime badge on each stock. |
| About 100 automated tests. | About 1,044 backend tests and 127 frontend tests, all passing, plus offline AI checks (6/6 chain, 11/11 portfolio, 15/15 rankings). |

## 3. What "agentic" means here (in simple words)
- **Agent** = an AI with a job description, a list of tools it's allowed to use, and rules.
- **Router** = the receptionist. It reads your question and passes it to the right specialist.
- **Tools** = buttons the AI can press to fetch data (portfolio snapshot, option chain,
  rankings). It has no "place order" button at all, so it can't trade by mistake.
- **Guardrails** = rules checked by code, not by the AI: limits on tool calls and request rates,
  the number-grounding check, and an audit log of every run (what data, which version).
- **Evals** = an exam for the AI. Fixed questions with known correct answers, rerun after every change.

### The specialists
1. **Option chain agent**: open interest (OI), put/call ratio and premiums for a stock or index.
2. **Portfolio agent**: holdings, profit and loss, cash and orders. *New this week:* holding
   reviews that start with the rupee gain or loss and suggest one specific thing to check next.
3. **Risk agent**: risk findings in the portfolio.
4. **Rankings / covered-call agent**: ranks covered calls, collars and short puts by annualised
   yield, using risk filters and F&O ban checks.
5. **External MCP connections**: plug in other data services safely. They're off by default and
   only allow-listed tools are exposed.

## 4. What changed, step by step (the story to tell)
1. **Foundation (Oct):** Kotak sign-in, holdings sync, safe manual orders with risk checks.
2. **First agent (26 Oct):** a read-only option chain chat that shows evidence and timestamps.
3. **Agent team (29 Oct):** unified chat, router, backup API keys, retry on rate limits, MCP config.
4. **Strategy brain (Nov):** covered-call ranking (IV, delta, probability of being called,
   cushion), separate blocking and warning flags, an Opportunities page.
5. **Proof with history (Nov–Dec):** 5-year NSE archive, backtests (covered calls, bull call
   spreads), rule replay, a payoff lab with 23 templates, collars and short puts.
6. **Market regime research (12 Dec):** checked whether the regime actually helps. Over 10,162
   cycles and 58 expiries, the covered-call overlay averaged about -0.04%. **So we kept strategy
   advice turned off.** That's a key point: we tested before trusting it.
7. **This week (uncommitted):** holding-review card in chat, end-of-day ranking from NSE closing
   prices (`fno_closing.py`), daily update scripts and desktop shortcuts to start and stop.

## 5. What to show on the website (demo order, about 10 minutes)
Start everything first with `scripts/start-neodesk.ps1`, then open `http://127.0.0.1:8000`.
Log in **before** the meeting.

1. **Landing page** (1 min): light and dark themes. Say: "This is the product."
2. **Portfolio & orders** (1 min): real holdings synced from Kotak. Don't place an order.
3. **AI chat** (4 min). This is the main part. Ask these three questions:
   - "Give me a summary of my portfolio." → total value, P&L, cash.
   - "Review my RELIANCE holding." (use a stock you actually hold) → the new review card with
     return on cost, the move needed to break even, and the ±5% rupee impact.
   - "What's the OI picture for NIFTY?" → the option chain agent. Point out the evidence
     timestamp and say: "Every number is checked against the data."
4. **Opportunities page** (2 min): the market mode banner, then covered calls and collars
   ranked by yield. Open one row's detail drawer to show the warning flags.
5. **Strategy Lab / Payoff lab / Backtest** (2 min): one payoff diagram and one backtest result.
   Say: "We test strategies on 5 years of data before trusting them."

**Tips:** do a full dry run an hour before. If the market is closed, say the data is the latest
close. If the AI is slow, show the saved chat history instead. Keep the regime research result
ready, because mentors like honest negatives.

## 6. Honest limitations (say these yourself, before he asks)
- The AI has no live paid model or broker verification in the automated tests. Tests use fakes.
- The latest broker data capture was 23 Nov. Live quotes are snapshots, not a tick stream.
- Strategy recommendations are deliberately **off**, because the regime evidence didn't support them.
- No automated trading. Automated strategies stay in paper mode.

## 7. What I plan to do next (pick 2–3 and ask his opinion)
1. **Commit and test this week's work:** holding reviews, closing-price rankings, daily scripts.
2. **Live evaluation:** run the agents on real questions with a real model and score the answers.
3. **Alerts agent:** tell me when a held stock gets a good covered-call opportunity.
4. **A better regime signal:** try other inputs (volatility, participant flows) and only turn on
   advice if it beats a baseline.
5. **Paper-trade tracking:** follow the agent's ranked ideas forward and measure real results.
6. **Deployment:** host it so others can use it (needs proper security review first).

### Questions to ask your mentor
- "Should I focus on better strategy research or on making the AI answers better?"
- "Is read-only plus grounded numbers the right safety model, or should it eventually suggest trades?"
- "How would you measure if the agent is actually useful?"
