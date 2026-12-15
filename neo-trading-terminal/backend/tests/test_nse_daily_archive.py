from datetime import date

from app.terminal.nse_daily_history import RETAINED_TABLES, candidates, prune, window_start
from app.terminal.nse_fo_download import remember_missing


def test_window_keeps_exactly_five_years():
    assert window_start(date(2026, 12, 14)) == date(2021, 12, 15)
    assert window_start(date(2028, 2, 29)) == date(2023, 3, 1)


def test_recent_weekends_are_tried_but_old_ones_skipped():
    days = list(candidates(date(2026, 11, 1), date(2026, 12, 14)))
    assert date(2026, 12, 13) in days            # Sunday within the last week
    assert date(2026, 11, 15) not in days        # old Sunday, not a known session
    assert date(2026, 11, 8) in days             # known special session


def test_a_fresh_404_is_retried_later():
    assert not remember_missing(date(2026, 12, 14), date(2026, 12, 14))
    assert not remember_missing(date(2026, 12, 8), date(2026, 12, 14))
    assert remember_missing(date(2026, 12, 1), date(2026, 12, 14))


class FakeConn:
    def __init__(self, present):
        self.present, self.calls, self.committed = present, [], False

    def execute(self, sql, params):
        self.calls.append((sql, params))
        outer = self

        class Result:
            rowcount = 3

            def fetchone(self):
                return (params[0] if params[0].split(".")[1] in outer.present else None,)
        return Result()

    def commit(self):
        self.committed = True


def test_prune_covers_puts_and_skips_missing_tables():
    assert "puts" in RETAINED_TABLES
    conn = FakeConn({"calls", "stocks", "sessions", "puts"})
    deleted = prune(conn, date(2021, 12, 15))
    assert deleted == {"calls": 3, "stocks": 3, "sessions": 3, "puts": 3}
    deletes = [p for sql, p in conn.calls if sql.startswith("DELETE")]
    assert deletes and all(p == (date(2021, 12, 15),) for p in deletes)
    assert conn.committed
