# NeoDesk live F&O implementation plan

Baseline: origin/main at 7ef8b60. Local proof precedes hosted rollout. Positions include paper and authenticated broker accounts.

Mark a task only after its acceptance check passes. Track implementation and live verification separately for 07, 20 and 24. See CHECKPOINT.md for evidence and resume instructions. Save a checkpoint below 10% available context if substantial work remains.

## Phase 1 — Collection (1/7)

- [x] 01 Establish baseline and tracker. Map entry points and run focused options-platform and MCP tests. Record pre-existing failures.
- [ ] 02 Provision local PostgreSQL with Compose, persistent storage, migrations and distinct reader and collector roles. Verify migration and persistence across restart.
- [ ] 03 Import NSE F&O contracts and underlying cash equities before each session. Verify expiry rollover and token reuse.
- [ ] 04 Prioritize cash equities, then ATM through +15% calls in the first two stock expiries. Allocate round-robin across stocks, rebalance each minute and verify the entitlement cap and REST overflow.
- [ ] 05 Collect remaining instruments via rate-limited REST. Save latest quotes and minute history. Verify handling of missing, duplicate and out-of-order data.
- [ ] 06 Run a singleton worker on the NSE session calendar. Verify recovery, bootstrap, credential errors and health states.
- [ ] 07 Measure a real NSE session with all browser tabs closed. Record counts, priority and universe coverage at 120 seconds, REST sweep, ages, throttling, reconnects and storage growth.

## Phase 2 — Automatic dashboard (0/5)

- [ ] 08 Add authenticated DB-backed status, expiries and chains. Verify browsing issues zero broker requests.
- [ ] 09 Automatically load owner-scoped market evidence on entry and context changes. Verify existing analysis works without manual fetch.
- [ ] 10 Pin selected evidence across browsing refreshes. Verify selections and costs survive multiple updates.
- [ ] 11 Publish committed refresh notifications via the existing WebSocket with a 15-second polling fallback. Verify reconnect convergence.
- [ ] 12 Show quote time, source, coverage and live, partial, stale, closed, sample and unavailable states. Test feed interruption and browser closure.

## Phase 3 — Covered Calls (0/8)

- [ ] 13 Add strategy registry, runs and opportunity storage with version, cutoff, counts, legs and metrics. Verify a multileg fixture.
- [ ] 14 Add gross premium yield, simple annualized yield and if-called return. Verify 2.00%, 24.33%, 7.00% and expiry-day null annualization.
- [ ] 15 Use session-effective published MWPL status. Flag invalid quotes and spread over 15%. Verify default exclusions and exact boundaries.
- [ ] 16 Publish completed runs atomically, order by input cutoff and stable ID and pin pagination. Verify concurrency and interrupted writes.
- [ ] 17 Provide registry, filterable and sortable yields and account-scoped positions endpoints. Verify deterministic order.
- [ ] 18 Add Strategies → Covered Calls → Yields and existing-analysis drill-down. Verify ranking, sorting and return navigation.
- [ ] 19 Show separate paper and broker positions using effective lot sizes and no duplicate share allocation. Verify uncovered quantities.
- [ ] 20 Verify full strategy workflow against saved quotes and paper/broker records. Show market and portfolio freshness independently.

## Phase 4 — MCP and hosted release (0/4)

- [ ] 21 Add the private read-only options MCP ranking tool. Verify API and MCP parity for the same run.
- [ ] 22 Test agent answers for yields, stale and partial data, and empty results. Verify one ranked query.
- [ ] 23 Stage always-on collector and private PostgreSQL for Render, confirm provider terms and verify restart, restore and expired sessions.
- [ ] 24 Roll out behind a flag, verify rollback and record the hosted mentor demo with run IDs, coverage, positions and MCP parity.

