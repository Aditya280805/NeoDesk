# Task 07 · Live NSE session

Run from neo-trading-terminal with Python 3.12. Install the backend dependencies as documented in AGENTS.md.

1. Set FNO_ADMIN_PASSWORD to a local secret and run `docker compose -f compose.fno.yml up -d --wait`. The default database name is neodesk and the default loopback port is 5433. An existing PostgreSQL 18 server with a dedicated database also works.
2. From backend, set DATABASE_URL to the database administrator's PostgreSQL DSN and set distinct secrets for FNO_READER_PASSWORD and FNO_COLLECTOR_PASSWORD. Run `python -m app.terminal.fno_store --configure-roles`. Keep secrets in process environment variables and percent-encode passwords when embedding them in a URI.
3. Switch DATABASE_URL to neodesk_collector's DSN. Set FNO_KOTAK_CONSUMER_KEY, FNO_KOTAK_MOBILE and FNO_KOTAK_UCC for an independently authorized collector account. Supply the account's current TOTP and MPIN at the hidden prompts. Use that account's verified stream entitlement in place of BUDGET, up to 3000. Keep the REST cadence at or below the account's verified rate. Update the calendar from exchange circulars for special sessions or holiday changes. The supplied file covers the 2026 exchange holiday calendar and Muhurat session. [NSE holiday calendar](https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf) · [NSE Muhurat session](https://archives.nseindia.com/content/circulars/FAOP76940.pdf)
4. Close dashboard tabs. In PowerShell, from backend, start just before the NSE session opens and keep the machine awake until close:

       python -m app.terminal.fno_collector --calendar ../docs/live-fno/nse-calendar-2026.json --login --stream-budget BUDGET --rest-interval 2 --once 2>&1 |
         Tee-Object -FilePath "$env:TEMP/neodesk-nse-phase1-session.jsonl"

5. Use the minute reports and the reader connection to fill in the record below. Collect start and end database bytes, then subtract them. Verify that history rows span the session with the browser closed. During the run, brief disconnect/reconnect testing is optional if it can be done without invalidating the session. Note any interruption explicitly. From December 7, 2026, the regular equity F&O close is 15:45 IST. The bundled calendar includes this change through the end of 2026. [NSE go-live circular](https://nsearchives.nseindia.com/content/circulars/FAOP77753.pdf) · [NSE timings FAQ](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf)

For the history check, run this query with the reader role. Replace the two timestamps with the verified trading window in IST.

```sql
SELECT min(sampled_at) AS first_sample, max(sampled_at) AS last_sample,
       count(*) AS samples, count(DISTINCT instrument_id) AS instruments
FROM fno.quotes_history
WHERE sampled_at >= '2026-11-23 09:15:00+05:30'::timestamptz
  AND sampled_at <  '2026-11-23 15:30:00+05:30'::timestamptz;
```

## Session record

| Item | Result |
|---|---|
| Live IST date and actual coverage window | Pending |
| Cash equities and F&O contracts | Pending |
| Allocated and acknowledged stream tokens | Pending |
| REST sweep duration and throughput | Pending |
| Quote age median and p95 | Pending |
| Priority calls fresh and two-sided / known eligible calls, at 120 s | Pending |
| Universe fresh and two-sided / known eligible calls, at 120 s | Pending |
| Calls with unknown or stale spot, by scope | Pending |
| Throttles, failures, and reconnects | Pending |
| PostgreSQL bytes at start, end, and growth | Pending |
| History timestamps showing collection with browser closed | Pending |
| Proposed freshness coverage target and retention | Pending |

Status: live verification pending. A REST-only or offline run does not verify the stream allocation and full session.

### Partial capture · 2026-11-23 IST

- At the 14:17 IST checkpoint, PostgreSQL covered minute samples from 13:02 through 14:16 across 615 distinct instruments. The opening interval was missed and browser closure across the full session was not verified.
- The 14:16 collector heartbeat reported 218 equities, 94,289 F&O contracts, and 500 allocated with 500 reported active subscriptions. At 120 seconds, 203 of 281 priority calls and 210 of 18,669 universe calls had fresh two-sided quotes.
- REST reported 41 failures and no completed sweep. The stream recorded 31 connections. The heartbeat reported a median quote age of −0.8 seconds and p95 of 2,125.2 seconds across its reported sample. The negative median merits checking feed clock skew before using these ages for rollout thresholds.
- Database size was about 54 MB after the former ranking archive was reclaimed. The cleanup during capture prevents using the original start and end database totals as a steady-state growth measurement. Repeat the full session using the updated collector.

## Depth quantity units for Covered Call ranking

If Kotak confirms the bid quantity units for this collector account, set FNO_REST_DEPTH_QUANTITY_UNIT and FNO_STREAM_DEPTH_QUANTITY_UNIT independently before launch. Use units for underlying units and lots for contract lots. Leave an unverified transport unset. The collector will still capture those market quotes, and the ranking will flag their bid size as unverified. The session coverage measurements above can still be recorded.
## Quote history retention

Run the database migrations as the database owner before starting an updated
collector. It automatically removes minute quote samples older than seven
calendar days in batches of up to 20,000 rows, at most once per minute while
running. Set `FNO_HISTORY_RETENTION_DAYS` or pass `--history-retention-days` to
change the window. A value of `0` disables pruning. Latest quotes, strategy
runs, and saved evidence are outside this policy.

Check `history_samples_pruned`, `history_cleanup_failures`, and
`database_bytes` in the session metrics. PostgreSQL normally reuses space
from deleted rows after vacuuming. The database file may stay the same size,
and the time window is not a hard disk-space limit. Use measured growth to
tune the window before expanding coverage.
