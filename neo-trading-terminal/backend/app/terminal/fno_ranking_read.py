"""Shared dashboard and options-agent query for saved strategy rankings."""
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.terminal.fno_read_service import FnoReadService
from app.terminal import fno_live_rankings
from app.terminal.fno_store import connect
from app.terminal.fno_strategy_store import list_definitions, read_completed_page

RANKING_TOOL = "query_ranked_strategy_opportunities"
ReturnSort = Literal["gross_premium_yield_pct", "annualized_yield_pct", "if_called_return_pct"]
Stock = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.&-]+$")]
METRICS = {
    "gross_premium_yield_pct": {
        "label": "Gross premium yield to expiry", "formula": "100 × call bid ÷ stock price",
    },
    "annualized_yield_pct": {
        "label": "Simple annualized yield", "formula": "gross premium yield × 365 ÷ days remaining",
    },
    "if_called_return_pct": {
        "label": "Gross if-called return at expiry", "formula": "100 × (strike − stock price + bid) ÷ stock price",
    },
}


class RankingQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    strategy_key: Literal["covered_call"] = "covered_call"
    underlying: Stock | None = None
    expiry: date | None = None
    sort_by: ReturnSort = "gross_premium_yield_pct"
    limit: Annotated[int, Field(strict=True, ge=1, le=25)] = 10
    run_id: UUID | None = None
    include_flagged: bool = False

    @field_validator("underlying")
    @classmethod
    def upper(cls, value):
        return value.upper() if value else None


class RankingQuestion(RankingQuery):
    message: Annotated[str, Field(min_length=1, max_length=2000)]

    @field_validator("message")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("Enter a ranking question.")
        return value.strip()

    def ranking_query(self):
        fields = self.model_dump(exclude={"message"})
        if "sort_by" not in self.model_fields_set:
            request = self.message.casefold()
            if "annualiz" in request or "annualis" in request:
                fields["sort_by"] = "annualized_yield_pct"
            elif "if called" in request or "if-called" in request or "assigned" in request:
                fields["sort_by"] = "if_called_return_pct"
        return RankingQuery.model_validate(fields)


def query_saved_rankings(dsn, strategy_key, *, run_id=None, offset=0, limit=50,
                         underlying=None, expiry=None, sort_by="gross_premium_yield_pct",
                         include_flagged=False, rate_percent=None):
    now = datetime.now(UTC)
    with connect(dsn) as db, db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        definition = next((row for row in list_definitions(db) if row["strategy_key"] == strategy_key), None)
        if definition is None:
            return None
        market = FnoReadService.metadata(db, now)
        live = fno_live_rankings.snapshot(db, dsn, definition, now, market, run_id, rate_percent)
        run = fno_live_rankings.page(live, offset, limit, underlying, expiry, sort_by, include_flagged) if live else read_completed_page(db, strategy_key, run_id=run_id, offset=offset, limit=limit,
                                  underlying=underlying, expiry=expiry, sort_by=sort_by,
                                  include_flagged=include_flagged)
    state = "unavailable"
    if run:
        age = now - run["input_cutoff"]
        max_age = timedelta(seconds=market["freshness_seconds"])
        if not timedelta() <= age <= max_age or market["state"] in {"stale", "unavailable"}:
            state = "stale"
        elif market["state"] == "market_closed":
            state = "market_closed"
        elif market["state"] == "partial" or run["coverage"].get("flagged") or run["coverage"].get("mwpl_evidence") is None:
            state = "partial"
        else:
            state = "live"
    return dict(strategy=definition, run=run, offset=offset, limit=limit,
                ranking_state=state, metric_definitions=METRICS)
