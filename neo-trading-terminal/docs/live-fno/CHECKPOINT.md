# Phase 1 checkpoint

Branch: codex/live-fno-phase1. Baseline: 7ef8b60. Progress: 20/24 overall, 6/7 in Phase 1, 5/5 in Phase 2, 7/8 in Phase 3, and 2/4 in Phase 4. [Task tracker](PLAN.md)

| Task | Verification |
|---|---|
| 01 | Baseline and entry points mapped. 29 existing options-platform API, eval, and MCP tests passed before implementation. The current manual evidence flow is the Options Platform Strategy UI → market-snapshot → owner-scoped analyses. |
| 02 | PostgreSQL 18 applied the migration twice, enforced collector/reader privileges, and retained a marker across restart. Docker is unavailable on this workstation, so verification used a disposable native PostgreSQL instance. The checked-in Compose startup is unverified. |
| 03 | Confirmed stock and derivative identity fixtures, contract expiry rollover, token reuse, and historical inactivation. Unknown derivative lot sizes stay null. |
| 04 | Confirmed cash-first subscription, round-robin stock allocation, near-money filtering, 3,000-token cap, overflow, subscription acknowledgement, and unsubscribe-before-add. |
| 05 | Confirmed delayed quote rejection, receipt/observation ordering, known versus missing fields, minute history deduplication, and oldest-due batches. REST receipt does not serve as verified exchange time. |
| 06 | Confirmed singleton lock, missing-credential state, holiday and special session handling, disconnect recovery, and snapshot bootstrap. Independent review identified incomplete stream bootstrap, deliberate disconnect counting, and never-updated frames. The collector now keeps incomplete quotes REST-eligible, detaches the intentional-close callback, and drops never-updated frames. |
| 07 | Runbook and minute metrics are ready. Live verification is open. Run the collector with separate Kotak credentials during the next confirmed NSE session and record the results in SESSION-07.md before marking the task complete. |

Focused verification after implementation: 40 tests passed with a PostgreSQL DSN. The production database, broker credentials, and live feed were outside the test run.

## Resume

Read PLAN.md and SESSION-07.md. Begin at Task 07. Run the measurement at the account's verified subscription and REST limits and enter measured coverage, cadence, and storage growth. Record the resulting retention and freshness decisions for the rollout. Task 08 moved ahead of live verification by request.

Full backend regression sweep: 890 passed and 1 failed. tests/test_options_harness.py::test_invalid_evidence_fails_and_records_sanitized_failure failed with the same assertion on pristine baseline 7ef8b60.

## Task 07 started locally · 2026-11-21 IST

Provisioned a persistent PostgreSQL cluster under %LOCALAPPDATA%\NeoDesk\FnoPhase1. PostgreSQL listens on 127.0.0.1:5433. Migrations succeeded and both roles signed in with SCRAM. Database credentials are Windows user-encrypted outside this checkout. The quote table was empty before the live run. The same directory contains Start-Task07.ps1 and will contain timestamped session logs.

Live capture is pending the next NSE market session and a Kotak collector login. Run the launcher in PowerShell 7 with the account's verified -StreamBudget. It prompts for missing broker details and runs the collector for one session. Leave Task 07 unchecked until the session record is filled in.

## Task 08 complete · 2026-11-21 IST

Added authenticated PostgreSQL-backed status, expiries, and chain routes under /api/options-platform/market. The API uses DATABASE_URL with the reader role. PostgreSQL-backed integration tests proved saved chain reads with no broker object or session, missing quote handling, coverage, and authentication. The focused backend run passed 36 tests. Browser integration followed in Tasks 09–10.

Task 07 remains open. The Codex reminder is scheduled once for Monday, November 23, 2026 at 08:50 IST. Keep the live coverage results in SESSION-07.md.

## Tasks 09 and 10 complete · 2026-11-21 IST

Task 09 loads an immutable, owner-scoped snapshot from PostgreSQL when Strategies opens or the NSE underlying or expiry changes. The broker-backed legacy snapshot API still supports its existing callers. Stored evidence preserves observed timestamps and unverified settlement semantics. The existing covered-call analysis works from a stored snapshot and remains theoretical when settlement or other required evidence is unavailable.

Task 10 refreshes the latest chain independently every 15 seconds while Strategies is visible. Snapshot, selected contracts, cost inputs and existing report survive refreshes. Use latest prices explicitly creates a new pinned snapshot for the displayed expiry. Task 11 can add WebSocket signals and reuse the current polling behavior as fallback.

Verification: 67 focused backend tests passed with PostgreSQL. All 94 frontend tests and lint passed. The focused frontend regression verified automatic loading on entry and both context changes, and preservation of the analysis through two chain updates.

Tasks 11–13 continued while Task 07 remained pending live verification.
The production build passed on retry. Next.js emitted an advisory for the installed version.

## Tasks 11–13 complete · 2026-11-21 IST

- 11: PostgreSQL commit notifications relay a data-free refresh signal through the authenticated WebSocket. The browser coalesces bursts, reloads on reconnect and polls on a 15-second interval when signals stop. Tests verify that rolled-back writes emit no invalidation, a committed update does, and reconnect and fallback reads retain pinned analysis.
- 12: The workspace displays the six market states, quote source and time, and fresh-contract coverage. Tests drive partial coverage, feed interruption and close through PostgreSQL and simulate closing and reopening the view. They do not stand in for Task 07 live coverage.
- 13: Migration 002 adds the Covered Call definition, versioned runs and generic opportunity storage with ordered legs. A test persisted a four-leg fixture, verified exact decimal metrics and coverage, and showed that an invalid retry preserves the previous staged rows. The migration was applied to the local database and the reader role retrieved the registry.

Verification: 54 focused backend tests and 94 frontend tests passed. Frontend lint passed. The next checkpoint records the Covered Call calculator work. Task 07 remains open and its Monday reminder is unchanged.
The production build passed on retry. The installed Next.js version emitted the same advisory as in Tasks 09–10.

## Tasks 14–16 complete · 2026-11-21 IST

- 14: The calculator uses Decimal, the current saved stock price and the best call bid. It verifies the 2.00% gross yield, 24.33% simple annualized yield and 7.00% gross if-called return example. Expiry day keeps annualized yield blank, and the contract is excluded at session close.
- 15: The worker reads the effective trade date from the official NSE ban CSV header and records source URL, retrieval time and SHA-256. Missing or invalid current-session evidence yields unknown status. Unusable, crossed, stale, too-small and over-15% spread quotes are flagged and excluded by default. Kotak's public documentation does not establish the quantity unit for each transport, so rows without verified units remain flagged.
- 16: The collector schedules the calculation from a repeatable-read snapshot during the session. Opportunity rows, legs, counts and the completion marker commit together. Latest reads order by input cutoff then run ID. Pinned page and detail reads keep the original run. Separate PostgreSQL connections verified visibility during publication and rollback.

Verification: 93 focused backend tests passed. The final 15 calculator and publication tests passed after adding pinned detail reads. Migration 003 was applied to the local database and collector permissions were verified. The downloader successfully parsed the historical November 20 NSE report. The ongoing ranking loop remains to be exercised with actual Kotak quotes during Task 07.

Resume at Task 17 for authenticated strategy, yields and positions reads. Task 07 remains open.

## Tasks 17–20 · 2026-11-21 IST

- 17 complete. Authenticated strategy registry, yield pages, pinned detail evidence and owner-scoped position reads are available. Stock and expiry filters, three return sorts, flagged-row inclusion and deterministic pagination use the saved run.
- 18 complete. Strategies opens Covered Call Yields. Filters and pagination preserve the selected ranking. Analyze opens the exact saved quote evidence in a new tab, with both contracts and the lot quantity preselected. Moving-average backtests and the existing collar analysis remain accessible.
- 19 complete. Paper and broker views show separate account inventory and timestamps. Verified deliverable shares are allocated once, in expiry order, with partial uncovered quantities visible. Unknown identity, lots, overlapping holdings and stale portfolio evidence suppress coverage claims. The paper view uses the recorded positions ledger. The existing simulator only opens long cash/option positions and signed futures, so the paper short-call reconciliation used a signed ledger fixture.
- 20 fixture verification passed. Saved 7-day and 35-day calls were recalculated and sorted against PostgreSQL, then opened as owner-scoped evidence. With 100 paper shares and two 100-unit calls, the second lot was uncovered. With 150 shares the second call had 50 covered and 50 uncovered. The independent broker fixture had different holdings, and a stale portfolio did not claim coverage even with fresh buyback quotes.

Task 20 remains open for live verification. After Task 07 records valid Kotak coverage, record the completed run ID and quote timestamps, recalculate at least one live row from its saved spot and bid, and reconcile paper holdings and authenticated broker holdings separately. Capture an existing broker short call where available and compare held, committed, free and uncovered shares against the account. Record market and portfolio timestamps independently. Use existing positions for reconciliation.

Backend verification: 105 tests passed across strategy and market APIs, PostgreSQL storage, calculation, and existing strategy workflows. Frontend verification covers the pinned drill-down and preselected legs.
All 95 frontend tests, lint and production build passed. Next.js continued to emit its advisory for the installed version.

## Tasks 20–22 · 2026-11-21 IST

- 20 remains open. Re-ran the saved-data verification. The local live database had zero quotes and zero completed runs, and there was no session capture log. NSE was closed on Saturday. Follow the existing live reconciliation steps once Task 07 produces a real run and the broker account is authenticated.
- 21 complete. The options specialist's private ranking capability exposes one read-only query_ranked_strategy_opportunities tool. The captured filters cannot be changed through MCP, and other scopes cannot discover or invoke it. The dashboard and tool share the same ranking read service, metric definitions and freshness calculation.
- 22 complete. Options chat includes Ask about Covered Call rankings. The answer is formatted deterministically from one ranked tool query. Tests verify highest gross and highest annualized yield, stable dashboard parity, timestamps and coverage, and stale, partial and empty outcomes. The lookup uses saved PostgreSQL data and a deterministic formatter.

Use the normal options chat scopes for chain and portfolio analysis. Ranking chat works with saved market runs and the existing private MCP listener. Resume with Task 20 live verification or Task 23 when requested. The Monday Task 07 reminder remains scheduled.
Verification: 28 focused backend tests, 95 frontend tests, lint and the production build passed. The installed Next.js version emitted its existing advisory.

## Tasks 23–24 prepared locally · 2026-11-21 IST

- 23 implementation ready. The opt-in Render Blueprint stages a separate web service, a single collector worker and a private paid PostgreSQL instance. It includes a pre-deploy migration and separate reader and collector roles. The worker supports cold idle staging and opt-in daily or expired-session login renewal. Local checks verified the Blueprint structure, session retry behavior, and a PostgreSQL restore into a separate scratch cluster. Render provisioning, authorization and managed recovery verification remain pending.
- 24 implementation ready. The production Blueprint defaults FNO_DASHBOARD_ENABLED to false. Local tests confirmed that switching it off hides and rejects stored F&O features and restores the legacy evidence form and endpoint. The hosted rollout and mentor session remain pending Tasks 07, 20 and 23.

Progress remains 20/24. Resume hosted work using HOSTED-RELEASE.md. This workstation has no Render API access or configured collector credentials. Provider terms and actual Task 07 retention measurements are still pending. The Monday reminder remains scheduled.

Local evidence: 46 focused backend tests and 96 frontend tests passed. Lint and the production build passed on retry. Next.js emitted its existing advisory. Separate process smoke tests verified two idle worker starts and new heartbeats. A cold backup of a disposable PostgreSQL cluster was restored at a distinct local port and retained the fixture run and collector status. Production defaults off even when deployed outside the existing Blueprint.

## Live-source checkpoint · 2026-11-23 IST

- 07 remains open. The capture began after the market opened and REST never completed a sweep by the checkpoint. See SESSION-07.md for the partial measurements.
- 20 remains open. Local API verification returned ranking `b0bb68f6-5a93-4ad8-bebc-717a74c7a527` at 14:17:54 IST. Pinning IREDA evidence returned the actual Kotak spot ₹128.86 at 14:17:52 and bid ₹0.70 at 14:17:46. Independent arithmetic matched the reported 0.543225% gross premium yield. The ranking reported stale while the collector was degraded. This row was flagged for wide spread and unverified bid size. A temporary empty paper account returned a fresh portfolio status and a stale market status independently. Authenticated broker holdings and any existing short-call reconciliation remain pending.
- 23 and 24 remain open. Render access and written provider permission for hosted use were unavailable. No staging deployment, managed recovery or production change was made. Local flag-off testing returned 404 for both the rankings and the new builder replay endpoint. The hosted runbook uses on-demand rankings.

Tracker remains 20/24.

## Local-only checkpoint · 2026-12-09 IST

- 07 remains open. The November 23 log was still the only capture, and no collector was running by 12:32 IST. Updated the bundled December calendar to use the 15:45 F&O close from December 7. Calendar boundary checks passed.
- 20 remains open. Restarted the local site and PostgreSQL. Health, Connections and Strategies returned HTTP 200. Complete the read-only Broker Positions check after the user's Kotak sign-in. The targeted tests reported 8 passed and 1 database-dependent test skipped.
- 23 and 24 remain deferred at the user's request. Tracker remains 20/24.

### Task 20 completed · 2026-12-09 IST

The authenticated Kotak trading dashboard showed six holdings and zero open positions. Covered Calls → Positions → Broker showed four holdings in the F&O catalogue. All four quantities matched, committed shares were zero, and free shares matched the deliverable quantities. No live short call existed to reconcile. The paper check and signed short-call fixtures are recorded above. The browser reported the broker portfolio as fresh at 12:39:18 IST and separately marked the November 23 market data stale. Together with the earlier yield and pinned-evidence verification against Kotak quotes, this completes Task 20. Tracker is now 21/24. Task 07 remains open and 23–24 remain deferred.
