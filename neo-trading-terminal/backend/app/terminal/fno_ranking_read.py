"""Shared dashboard and options-agent query for saved strategy rankings."""
import re
from decimal import Decimal
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.terminal.fno_read_service import FnoReadService
from app.terminal.catalogue import IST
from app.terminal import fno_live_rankings
from app.terminal.fno_store import connect
from app.terminal.fno_strategy_store import list_definitions, read_completed_page

RANKING_TOOL = "query_ranked_strategy_opportunities"
ReturnSort = Literal["gross_premium_yield_pct", "annualized_yield_pct", "if_called_return_pct",
                     "downside_cushion_pct", "prob_called", "risk_adjusted_yield", "annualized_net_yield", "net_credit_pct"]
COLLAR_SORTS = {"net_credit_pct", "annualized_net_yield"}
Stock = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.&-]+$")]
METRICS = {
    "annualized_net_yield": {"label": "Annualized net yield", "formula": "100 × (call bid − put ask) ÷ spot × 365 ÷ days"},
    "net_credit_pct": {"label": "Net premium to expiry", "formula": "100 × (call bid − put ask) ÷ spot"},
    "net_credit": {"label": "Net credit per share", "formula": "Call bid − put ask"},
    "floor_pct": {"label": "Expiry floor return", "formula": "100 × (put strike − spot + net credit) ÷ spot"},
    "cap_pct": {"label": "Expiry cap return", "formula": "100 × (call strike − spot + net credit) ÷ spot"},
    "max_loss_pct": {"label": "Maximum loss at expiry", "formula": "max(0, −floor return)"},

    "downside_cushion_pct": {"label": "Downside cushion", "formula": "100 × bid ÷ spot"},
    "prob_called": {"label": "Risk-neutral ITM probability", "formula": "N(d2), without dividends"},
    "risk_adjusted_yield": {"label": "Risk-adjusted yield", "formula": "Annualized yield × (1 − probability) × liquidity / 100"},
    "liquidity_score": {"label": "Liquidity", "formula": "100 × max(0, 1 − spread ratio / 0.15)"},
    "flags": {"label": "Eligibility", "formula": "Unknown or banned MWPL blocks a row. Wide spreads and unverified bid size are warnings."},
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

    strategy_key: Literal["covered_call", "collar"] = "covered_call"
    underlying: Stock | None = None
    expiry: date | None = None
    sort_by: ReturnSort = "annualized_yield_pct"
    min_days: int = Field(default=7, ge=0, le=365)
    max_days: int | None = Field(default=None, ge=1, le=365)
    max_loss_pct: Decimal | None = Field(default=None, ge=0)
    min_cushion_pct: Decimal | None = Field(default=None, ge=0, le=100)
    max_prob_called: Decimal | None = Field(default=None, ge=0, le=1)
    min_liquidity: int | None = Field(default=None, ge=0, le=100)
    holdings_only: bool = False
    limit: Annotated[int, Field(strict=True, ge=1, le=25)] = 10
    run_id: UUID | None = None
    include_flagged: bool = False

    @model_validator(mode="before")
    @classmethod
    def default_strategy_sort(cls, value):
        if isinstance(value, dict) and value.get("strategy_key") == "collar" and "sort_by" not in value:
            return dict(value, sort_by="net_credit_pct")
        return value

    @model_validator(mode="after")
    def strategy_metrics(self):
        if self.strategy_key == "covered_call" and (self.sort_by in COLLAR_SORTS or self.max_loss_pct is not None):
            raise ValueError("Collar metrics require the collar strategy.")
        if self.strategy_key == "collar" and self.sort_by not in COLLAR_SORTS:
            raise ValueError("Collars rank by net premium or annualized net yield.")
        return self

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
        request = self.message.casefold().replace("’", "'")
        days = re.search(r"\bunder\s+(\d{1,3})\s+days?\b", request)
        if days and "max_days" not in self.model_fields_set and 1 <= int(days[1]) <= 365:
            fields["max_days"] = int(days[1])
        if "holdings_only" not in self.model_fields_set:
            fields["holdings_only"] = bool(re.search(r"\b(my holdings|i own|owned)\b", request))
        if "strategy_key" not in self.model_fields_set and re.search(r"\bcollars?\b", request):
            fields.update(strategy_key="collar", sort_by="annualized_net_yield" if re.search(r"annuali[sz]", request) else "net_credit_pct")
        if fields["strategy_key"] == "collar" and "expiry" not in self.model_fields_set:
            expiry = re.search(r"\bexpiry\s+(\d{4}-\d{2}-\d{2})\b", request)
            if expiry:
                try:
                    fields["expiry"] = date.fromisoformat(expiry[1])
                except ValueError:
                    pass
        if fields["strategy_key"] == "collar" and "max_loss_pct" not in self.model_fields_set:
            loss = re.search(r"\b(?:max(?:imum)? loss(?: of)?|loss (?:under|up to))\s+(\d+(?:\.\d+)?(?:e[+-]?\d{1,2})?)\s*%", request)
            if loss:
                fields["max_loss_pct"] = loss[1]
        symbol = re.search(r"(?i:(?:covered calls?|collars?) on)\s+([A-Z][A-Z0-9&_.-]{0,63})\b", self.message)
        if symbol and symbol[1] not in {"MY", "THE", "ALL", "OWNED"} and "underlying" not in self.model_fields_set:
            fields["underlying"] = symbol[1]
        if "sort_by" not in self.model_fields_set and fields["strategy_key"] != "collar":
            if "less likely" in request or "least likely" in request or "won't get called" in request:
                fields["sort_by"] = "prob_called"
            elif "risk-adjusted" in request or "risk adjusted" in request:
                fields["sort_by"] = "risk_adjusted_yield"
            elif "safe" in request or "cushion" in request:
                fields["sort_by"] = "downside_cushion_pct"
            elif "gross" in request and "called" not in request:
                fields["sort_by"] = "gross_premium_yield_pct"
            elif "annualiz" in request or "annualis" in request:
                fields["sort_by"] = "annualized_yield_pct"
            elif "if called" in request or "if-called" in request or "assigned" in request:
                fields["sort_by"] = "if_called_return_pct"
        return RankingQuery.model_validate(fields)


def query_saved_rankings(dsn, strategy_key, *, run_id=None, offset=0, limit=50,
                         underlying=None, expiry=None, sort_by=None,
                         min_days=7, max_days=None, min_cushion_pct=None, max_prob_called=None,
                         min_liquidity=None, holdings_only=False, holdings=None,
                         include_flagged=False, rate_percent=None, max_loss_pct=None, closing=None):
    sort_by = sort_by or ("net_credit_pct" if strategy_key == "collar" else "gross_premium_yield_pct")
    filters = dict(min_days=min_days, max_days=max_days, min_cushion_pct=min_cushion_pct,
                   max_prob_called=max_prob_called, min_liquidity=min_liquidity, holdings_only=holdings_only)
    now = datetime.now(UTC)
    options = dict(offset=offset, limit=limit, underlying=underlying, expiry=expiry,
                   sort_by=sort_by, include_flagged=include_flagged, holdings=holdings, **filters)
    # Release the transaction before downloading. If unavailable, re-read the
    # definition and market in the same transaction as the broker quotes.
    for prefer_close in (True, False):
        with connect(dsn) as db, db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            definition = next((row for row in list_definitions(db) if row["strategy_key"] == strategy_key), None)
            if definition is None:
                return None
            market = FnoReadService.metadata(db, now)
            use_close = prefer_close and closing and strategy_key in {"covered_call", "collar"} and (
                run_id or market["state"] in {"stale", "unavailable", "market_closed"})
            if not use_close:
                snapshot = fno_live_rankings.snapshot(db, dsn, definition, now, market, run_id, rate_percent)
                if snapshot is None:
                    run = None if strategy_key == "collar" else read_completed_page(db, strategy_key, run_id=run_id, **options)
                break
        last = market.get("last_quote_received_at")
        since = datetime.fromisoformat(last).astimezone(IST).date().isoformat() if last else None
        snapshot = closing.get(strategy_key, now, run_id, since=since)
        if snapshot is not None:
            break
    if snapshot is not None:
        run = fno_live_rankings.page(snapshot, max_loss_pct=max_loss_pct, **options)
    state = "unavailable"
    definitions = METRICS
    if run and run.get("source") == "nse_eod":
        state = "historical_close"
        definitions = {key: dict(metric, formula=metric["formula"].replace("bid", "close").replace("ask", "close"))
                       for key, metric in METRICS.items() if key != "flags"}
        definitions["flags"] = {"label": "Eligibility", "formula": "Unknown or banned MWPL blocks a row."}
    elif run:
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
                ranking_state=state, metric_definitions=definitions,
                filters=dict(filters, underlying=underlying, expiry=expiry, sort_by=sort_by, include_flagged=include_flagged,
                             **({"max_loss_pct": max_loss_pct} if strategy_key == "collar" else {})))
