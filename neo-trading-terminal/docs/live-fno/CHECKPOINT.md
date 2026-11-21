# Phase 1 checkpoint

Branch: codex/live-fno-phase1. Baseline: 7ef8b60. Progress: 7/24 overall, 6/7 in Phase 1, and 1/5 in Phase 2. [Task tracker](PLAN.md)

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

Added authenticated PostgreSQL-backed status, expiries, and chain routes under /api/options-platform/market. The API uses DATABASE_URL with the reader role. PostgreSQL-backed integration tests proved saved chain reads with no broker object or session, missing quote handling, coverage, and authentication. The focused backend run passed 36 tests. Browser integration resumes with Task 09.

Task 07 remains open. The Codex reminder is scheduled once for Monday, November 23, 2026 at 08:50 IST. Keep the live coverage results in SESSION-07.md.
