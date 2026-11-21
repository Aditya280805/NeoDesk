# Task 07 · Live NSE session

Run from neo-trading-terminal with Python 3.12. Install the backend dependencies as documented in AGENTS.md.

1. Set FNO_ADMIN_PASSWORD to a local secret and run `docker compose -f compose.fno.yml up -d --wait`. The default database name is neodesk and the default loopback port is 5433. An existing PostgreSQL 18 server with a dedicated database also works.
2. From backend, set DATABASE_URL to the database administrator's PostgreSQL DSN and set distinct secrets for FNO_READER_PASSWORD and FNO_COLLECTOR_PASSWORD. Run `python -m app.terminal.fno_store --configure-roles`. Keep secrets in process environment variables and percent-encode passwords when embedding them in a URI.
3. Switch DATABASE_URL to neodesk_collector's DSN. Set FNO_KOTAK_CONSUMER_KEY, FNO_KOTAK_MOBILE and FNO_KOTAK_UCC for an independently authorized collector account. Supply the account's current TOTP and MPIN at the hidden prompts. Use that account's verified stream entitlement in place of BUDGET, up to 3000. Keep the REST cadence at or below the account's verified rate. Update the calendar from exchange circulars for special sessions or holiday changes. The supplied file covers the 2026 exchange holiday calendar and Muhurat session. [NSE holiday calendar](https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf) · [NSE Muhurat session](https://archives.nseindia.com/content/circulars/FAOP76940.pdf)
4. Close dashboard tabs. In PowerShell, from backend, start just before the NSE session opens and keep the machine awake until close:

       python -m app.terminal.fno_collector --calendar ../docs/live-fno/nse-calendar-2026.json --login --stream-budget BUDGET --rest-interval 2 --once 2>&1 |
         Tee-Object -FilePath "$env:TEMP/neodesk-nse-phase1-session.jsonl"

5. Use the minute reports and the reader connection to fill in the record below. Collect start and end database bytes, then subtract them. Verify that history rows span the session with the browser closed. During the run, brief disconnect/reconnect testing is optional if it can be done without invalidating the session. Note any interruption explicitly.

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

## Depth quantity units for Covered Call ranking

If Kotak confirms the bid quantity units for this collector account, set FNO_REST_DEPTH_QUANTITY_UNIT and FNO_STREAM_DEPTH_QUANTITY_UNIT independently before launch. Use units for underlying units and lots for contract lots. Leave an unverified transport unset. The collector will still capture those market quotes, and the ranking will flag their bid size as unverified. The session coverage measurements above can still be recorded.
