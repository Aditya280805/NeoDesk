# Hosted F&O staging and release

The production Blueprint sets `FNO_DASHBOARD_ENABLED=false`. The opt-in staging Blueprint lives at `neo-trading-terminal/render.fno-staging.yaml` relative to the Git root. Staging provisions one web service, one worker and a paid PostgreSQL database in Singapore. The database disallows external network connections. Review the instance plans and disk sizing in Render before creating resources. [Render Blueprint reference](https://render.com/docs/blueprint-spec) · [Render private network](https://render.com/docs/private-network)

## Task 23 · Staging

1. Provision or adopt the database named `neodesk-fno-staging-db` in the same Render workspace and region. Set **Internal connection** for all F&O database access. Give the staging web service a reader DSN and the worker a collector DSN for this database. Use `neodesk_reader` and `neodesk_collector` as the respective usernames. Set distinct secrets `FNO_READER_PASSWORD` and `FNO_COLLECTOR_PASSWORD` in the worker's migration environment. The worker pre-deploy step uses the linked administrator DSN to apply migrations and grant roles. Percent-encode passwords embedded in DSNs.
2. Deploy the opt-in Blueprint with `FNO_COLLECTION_ENABLED=false`. The idle worker maintains an unavailable status and opens no broker session. Sign in to staging and confirm the web service can read the status via the reader role. Use a separate staging account and SQLite disk. Keep live trading disabled.
3. Confirm the Kotak agreement and NSE data terms for the hosted audience, retention, cloud collection and agent use. Verify the collector account's subscription and REST limits and its allowed outbound network addresses with Kotak. Record confirmation in the evidence table. [NSE data usage and sharing policy](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/NSE_Data_Sharing_and_Usage_Policy_0.pdf) · [Kotak TOTP authentication](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/authentication.md)
4. Put the separate collector's `FNO_KOTAK_CONSUMER_KEY` in the worker environment. Set `FNO_STREAM_BUDGET` and `FNO_REST_INTERVAL` from Task 07. Streaming service login uses `FNO_KOTAK_MOBILE`, `FNO_KOTAK_UCC`, `FNO_KOTAK_TOTP_SECRET`, and `FNO_KOTAK_MPIN` in the worker only. Enable hosted credential use as permitted by the provider. The worker renews its session on the next session or after a stream authentication failure, with backoff on rejected credentials. Configure depth units by transport only where verified. Review the bundled NSE session calendar before opening collection and keep it current for future special sessions.
5. Set `FNO_COLLECTION_ENABLED=true` in staging and observe a short market-hours window. Restart the worker. Verify one collector owns the database lock, previously stored quotes survive, and coverage resumes once quotes arrive. Test authentication recovery in an isolated staging window. Confirm the UI reports stale or unavailable data while the stream cannot reconnect, and that it returns to live or partial coverage when data resumes.
6. Use the paid database's Recovery page to create an export and restore it into a new isolated database. Check catalogue, latest quotes, sampled history and role permissions. Recalculate a ranking from the restored inputs and check its legs and exclusion counts. Record the restore point and elapsed time. Use Render's point-in-time recovery for a production incident when applicable. [Render PostgreSQL backups and restore](https://render.com/docs/postgresql-backups)
7. Use Task 07's measured daily growth and the provider's retention terms to set a storage budget and retention window for quote history. Check the collector's minute logs and the authenticated market status endpoint for data age, counts, connection errors and storage growth. Record alert thresholds and a backup schedule before production. Until the measurements are available, keep staging capture limited to the verification window.

## Task 24 · Production release and rollback

1. After Tasks 07, 20 and 23 are verified, deploy the reviewed commit with production `FNO_DASHBOARD_ENABLED=false`. Validate the legacy broker-evidence form, existing analytics and backtests before opening the new feature. Keep the old database and migration state intact for rollback.
2. Point the production API at its private reader DSN, deploy its separately authorized collector, and complete a short collection smoke check. Set `FNO_DASHBOARD_ENABLED=true` in the production configuration and deploy. The hosted API, dashboard and options-agent ranking tool share the on-demand ranking reader.
3. During open NSE hours, close every dashboard tab and verify that fresh quotes continue arriving. Reopen **Strategies → Covered Calls** and verify automatic loading. Record its run ID, cutoff time, eligible and fresh counts, and exclusions. Compare one identical filtered query in **Options chat → Ask about Covered Call rankings** while that run is still cached. Check paper and broker Positions separately, and confirm stale or unavailable behavior during a controlled feed interruption.
4. Exercise rollback by setting `FNO_DASHBOARD_ENABLED=false` and redeploying. Confirm the historical strategy lab and the legacy **Fetch market evidence** workflow work, and the stored F&O and agent ranking endpoints are unavailable. If stopping collection is also necessary, idle the collector independently. Preserve PostgreSQL and SQLite state so the previous release can be re-enabled. Record both flag transitions and verify the final intended setting.

## Evidence record

| Check | Result |
|---|---|
| Render staging deployment IDs and private connectivity | Pending |
| Written data-use and collector authorization | Pending |
| Hosted worker restart and session recovery | Pending |
| Render recovery export and isolated restore | Pending |
| Measured retention and capacity | Pending Task 07 |
| Production deployment ID and release flag transitions | Pending |
| Mentor demo run ID, timestamp, coverage, Positions and MCP parity | Pending Tasks 07, 20 and 23 |
