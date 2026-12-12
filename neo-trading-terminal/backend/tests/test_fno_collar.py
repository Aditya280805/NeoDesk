from datetime import timedelta
from decimal import Decimal

from app.terminal.fno_live_rankings import page
from test_fno_covered_call import AGE, CLOSE, NOW, VALID, fixtures


def test_collar_matches_same_expiry_stock_and_lot():
    from app.terminal.fno_collar import collar_candidates

    stock, call = fixtures(VALID)
    put = {**call, "id": "pe", "option_type": "PE", "strike": Decimal(950),
           "payload": {"bid": "9", "ask": "10", "ask_quantity": "1", "depth_quantity_unit": "lots"}}
    rows, coverage, _ = collar_candidates([
        stock, call, put, {**put, "id": "later", "expiry": put["expiry"] + timedelta(days=7)},
        {**put, "id": "different", "underlying": "OTHER"}, {**put, "id": "wrong-lot", "lot_size": 50},
        {**put, "id": "itm", "strike": Decimal(1010)},
    ], [], NOW, CLOSE, AGE)
    row, = rows
    metrics = row["metrics"]
    assert coverage["candidates"] == coverage["ranked"] == 1
    assert not row["blocked"]
    assert [leg["instrument_id"] for leg in row["legs"]] == ["eq", "ce", "pe"]
    assert [Decimal(metrics[key]) for key in ("net_credit", "floor_pct", "cap_pct", "max_loss_pct")] == [10, -4, 6, 4]
    assert Decimal(metrics["annualized_net_yield"]).quantize(Decimal(".01")) == Decimal("12.17")
    row["expiry"] = row["expiry"].isoformat()
    run = dict(opportunities=rows, strategy_key="collar")
    options = dict(offset=0, limit=25, underlying=None, expiry=None, sort_by="annualized_net_yield", include_flagged=False)
    assert page(run, **options, max_loss_pct=4)["total"] == 1
    filtered = page(run, **options, max_loss_pct=3)
    assert filtered["total"] == 0 and filtered["filter_exclusions"] == {"max_loss_pct": 1}


def test_unusable_put_quote_is_blocked():
    from app.terminal.fno_collar import collar_candidates

    stock, call = fixtures(VALID)
    put = {**call, "id": "pe", "option_type": "PE", "strike": Decimal(950),
           "order_at": NOW - 2 * AGE, "payload": {"bid": "11", "ask": "10", "ask_quantity": 0,
                                                   "depth_quantity_unit": "units"}}
    rows, coverage, _ = collar_candidates([stock, call, put], None, NOW, CLOSE, AGE)
    row, = rows
    assert set(row["flags"]) >= {"mwpl_unknown", "put_stale", "put_crossed_quote", "put_ask_size_shortfall"}
    assert row["blocked"] and coverage["blocked"] == 1


def test_numeric_loss_filter_in_evidence_retains_display_precision():
    from app.terminal.fno_ranking_answer import assert_numbers_grounded, ranking_answer
    from app.terminal.fno_ranking_read import METRICS, RankingQuery

    query = RankingQuery(strategy_key="collar", max_loss_pct="3.9")
    run = dict(input_cutoff=NOW.isoformat(), coverage={}, opportunities=[])
    result = dict(run=run, metric_definitions=METRICS, ranking_state="live", filters={"max_loss_pct": 3.9})
    answer = ranking_answer(query, result)
    assert "maximum loss (%) 3.9." in answer
    assert not assert_numbers_grounded(answer, result)


def test_postgres_archive_reads_puts_and_supports_legacy_calls_only():
    import os
    from datetime import date, timedelta
    from io import BytesIO
    from zipfile import ZipFile

    import psycopg
    import pytest

    from app.terminal.nse_archive_history import NseArchive
    from app.terminal.nse_archive_puts import import_puts
    from app.terminal.nse_eod_options import archive_name
    from test_nse_eod_options import archive_bytes

    dsn = os.environ.get("FNO_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Disposable FNO_TEST_DATABASE_URL is required")
    day = date(2026, 12, 10)
    archive = NseArchive(dsn)
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute("CREATE SCHEMA nse_daily_history")
        try:
            db.execute("CREATE TABLE nse_daily_history.stocks (symbol text, day date, close numeric)")
            db.execute("""
                CREATE TABLE nse_daily_history.calls
                    (symbol text, day date, expiry date, strike numeric, close numeric, lot integer)
            """)
            db.execute("INSERT INTO nse_daily_history.stocks VALUES ('ABC', '2026-12-10', 100)")
            db.execute("INSERT INTO nse_daily_history.calls VALUES ('ABC', '2026-12-10', '2026-12-24', 105, 4, 10)")
            legacy = archive.dataset("ABC", start=day, end=day)
            assert [r["kind"] for r in legacy["rows"] if r["row_type"] == "contract"] == ["equity", "call"]
            expiry = day + timedelta(days=14)
            payload = BytesIO()
            with ZipFile(BytesIO(archive_bytes(day, expiry))) as source, ZipFile(payload, "w") as target:
                csv = source.read(archive_name(day)).decode()
                target.writestr(archive_name(day), csv.replace("NIFTY,IDO", "ABC,STO").replace("25000", "95"))
            assert import_puts(db, payload.getvalue(), day) == 1
            assert import_puts(db, payload.getvalue(), day) == 1
            assert db.execute("SELECT count(*) FROM nse_daily_history.puts").fetchone()[0] == 1
            dataset = archive.dataset("ABC", start=day, end=day)
            put, = [r for r in dataset["rows"] if r.get("kind") == "put"]
            assert put["contract_id"] == "ABC:2026-12-24:P95"
        finally:
            db.execute("DROP TABLE IF EXISTS nse_daily_history.puts, nse_daily_history.calls, nse_daily_history.stocks")
            db.execute("DROP SCHEMA nse_daily_history")
