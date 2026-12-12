from datetime import date

from app.terminal.nse_archive_history import build_dataset


def test_archive_emits_distinct_put_rows_at_equal_strike():
    day, expiry = date(2026, 12, 10), date(2026, 12, 24)
    dataset = build_dataset("ABC", [(day, 100)], [(day, expiry, 100, 3, 10)],
                            {expiry: 99}, puts=[(day, expiry, 100, 2, 10)])
    rows = [r for r in dataset["rows"] if r["contract_id"] == "ABC:2026-12-24:P100"]
    assert {r["row_type"] for r in rows} == {"contract", "quote", "settlement"}
    assert next(r for r in rows if r["row_type"] == "contract")["kind"] == "put"
