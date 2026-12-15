"""Authenticated reads for saved strategy runs and owner-scoped positions."""
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from app.terminal.fno_positions import broker_inventory, nearest_lots, paper_inventory, position_market, reconcile_positions
from app.terminal.fno_ranking_read import ReturnSort, query_saved_rankings
from app.terminal.fno_store import connect
from app.terminal import fno_live_rankings
from app.terminal.fno_strategy_store import list_definitions, read_completed_opportunity
from app.terminal.options_market_contracts import MarketContract, MarketQuote, StrategyMarketEvidence
from app.terminal.options_platform_store import PlatformStoreBusyError
from pydantic import ValidationError
from .fno_market import Reader, read, require_fno_dashboard
from .options_agent import get_user_id

router = APIRouter(prefix="/strategies")
from app.terminal.fno_replay import ArchiveReplay, Rules, Replay, price_legs, simulate


@router.get("/builder/rules")
def rules(request: Request):
    owner = get_user_id(request)
    require_fno_dashboard(request.app.state.config)
    with request.app.state.store.connect() as db:
        return [Rules.model_validate_json(row[0]) for row in db.execute(
            "SELECT definition FROM user_replay_rules WHERE owner=? ORDER BY name", (owner,))]


@router.post("/builder/rules")
def save_rules(body: Rules, request: Request):
    owner = get_user_id(request)
    require_fno_dashboard(request.app.state.config)
    with request.app.state.store.connect() as db:
        db.execute("INSERT INTO user_replay_rules VALUES (?,?,?) ON CONFLICT(owner,name) DO UPDATE SET definition=excluded.definition",
                   (owner, body.name, body.model_dump_json()))
    return body


@router.get("/builder/instruments")
def replay_instruments(reader: Reader, response: Response, symbol: Annotated[str, Query(min_length=1, max_length=64)]):
    def query():
        with connect(reader.dsn) as db:
            return db.execute("""SELECT i.id, i.symbol, i.lot_size FROM fno.instruments i
                WHERE i.underlying=%s AND EXISTS (SELECT 1 FROM fno.quotes_history h WHERE h.instrument_id=i.id)
                ORDER BY i.kind,i.expiry,i.strike,i.id LIMIT 1000""", (symbol.strip().upper(),)).fetchall()
    return read(response, query)


@router.post("/builder/backtest")
def replay(body: Replay, reader: Reader, response: Response):
    def query():
        with connect(reader.dsn) as db:
            rows = db.execute("""SELECT instrument_id,sampled_at,payload FROM fno.quotes_history
                WHERE instrument_id=ANY(%s) AND sampled_at >= %s AND sampled_at < %s AND received_at < %s
                AND order_at BETWEEN received_at - interval '120 seconds' AND received_at
                ORDER BY sampled_at""", ([leg.instrument for leg in body.rules.legs], body.start, body.end, body.end))
            return simulate(body, rows)
    return read(response, query)


def _archive(request):
    archive = getattr(request.app.state, "nse_archive", None)
    if archive is None:
        raise HTTPException(503, "The NSE daily archive is not configured (set NSE_ARCHIVE_DSN).")
    return archive


@router.get("/builder/archive/instruments")
async def archive_replay_instruments(request: Request, symbol: Annotated[str, Query(min_length=1, max_length=64)],
                                     expiry: date | None = None):
    get_user_id(request)
    archive = _archive(request)
    symbol = symbol.strip().upper()
    try:
        if expiry is None:
            expiries = await run_in_threadpool(archive.option_expiries, symbol)
            return {"symbol": symbol, "expiries": [e.isoformat() for e in expiries]}
        instruments = await run_in_threadpool(archive.replay_instruments, symbol, expiry)
        return {"symbol": symbol, "expiry": expiry.isoformat(), "instruments": instruments}
    except Exception:
        raise HTTPException(503, "The NSE daily archive is unavailable.") from None


@router.post("/builder/archive/backtest")
async def archive_replay(body: ArchiveReplay, request: Request):
    get_user_id(request)
    archive = _archive(request)
    try:
        rows = await run_in_threadpool(archive.replay_rows, [leg.instrument for leg in body.rules.legs], body.start, body.end)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except Exception:
        raise HTTPException(503, "The NSE daily archive is unavailable.") from None
    result = simulate(body, rows)
    days = sorted({r["sampled_at"] for r in rows})
    warnings = []
    try:
        for symbol in sorted({leg.instrument.split(":")[0] for leg in body.rules.legs}):
            jumps = [d for d in await run_in_threadpool(archive.adjustment_days, symbol) if body.start < d <= body.end]
            if jumps:
                warnings.append(f"{symbol} has a split or bonus on {', '.join(d.isoformat() for d in jumps)}. "
                                "Archive prices are not adjusted, so moves across that day are not real.")
    except Exception:
        warnings.append("Could not check for splits or bonuses in this window.")
    return {**result, "source": "nse_daily_archive", "price_basis": "daily close (bid = ask = close, no spread)",
            "first_day": days[0] if days else None, "last_day": days[-1] if days else None, "warnings": warnings,
            "note": ("The signal fires on one close and the entry fills at the next close all legs share. "
                     "The exit mark is the last close all legs share, so an option is marked on its final traded day, not settled.")}


@router.post("/builder/live")
def live_rule(body: Rules, reader: Reader, response: Response):
    def query():
        with connect(reader.dsn) as db:
            rows = db.execute("""SELECT instrument_id,payload FROM fno.quotes_latest
                WHERE instrument_id=ANY(%s) AND order_at BETWEEN now()-interval '120 seconds' AND now()""",
                ([leg.instrument for leg in body.legs],))
            marks = price_legs(body, rows)
            if marks is None:
                return {"entry_debit": None, "triggered": None}
            return {"entry_debit": marks[0], "triggered": body.max_entry_debit is None or marks[0] <= body.max_entry_debit}
    return read(response, query)

@router.get("")
def strategies(response: Response, reader: Reader):
    def query():
        with connect(reader.dsn) as db:
            return list_definitions(db)
    return read(response, query)


@router.get("/{key}/yields")
async def yields(request: Request, response: Response, reader: Reader, key: str, run_id: UUID | None = None,
           underlying: Annotated[str | None, Query(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_.&-]+$')] = None, expiry: date | None = None,
           include_flagged: bool = False, sort_by: ReturnSort | None = None,
           min_days: Annotated[int, Query(ge=0, le=365)] = 7,
           max_days: Annotated[int | None, Query(ge=1, le=365)] = None,
           max_loss_pct: Annotated[Decimal | None, Query(ge=0)] = None,
           min_cushion_pct: Annotated[Decimal | None, Query(ge=0, le=100)] = None,
           max_prob_called: Annotated[Decimal | None, Query(ge=0, le=1)] = None,
           min_liquidity: Annotated[int | None, Query(ge=0, le=100)] = None,
           holdings_only: bool = False,
           offset: Annotated[int, Query(ge=0, le=1000000)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    if key == "collar" and sort_by not in {None, "net_credit_pct", "annualized_net_yield"}:
        raise HTTPException(422, "Collars rank by net premium or annualized net yield.")
    if key == "covered_call" and (sort_by in {"net_credit_pct", "annualized_net_yield"} or max_loss_pct is not None):
        raise HTTPException(422, "Collar metrics require the collar strategy.")
    holdings = None
    if holdings_only:
        from app.terminal.fno_positions import ranking_holdings
        holdings = ranking_holdings(await positions(request, response, reader, "covered_call", "broker"))

    def query():
        mcp = getattr(getattr(request.app.state, "options_agent", None), "mcp", None)
        result = query_saved_rankings(
            reader.dsn, key, run_id=run_id, offset=offset, limit=limit,
            closing=getattr(mcp, "closing_rankings", None),
            rate_percent=getattr(getattr(request.app.state, "config", None), "options_risk_free_rate_percent", None),
            underlying=underlying.upper() if underlying else None, expiry=expiry,
            include_flagged=include_flagged, sort_by=sort_by, holdings=holdings,
            min_days=min_days, max_days=max_days, min_cushion_pct=min_cushion_pct, max_loss_pct=max_loss_pct,
            max_prob_called=max_prob_called, min_liquidity=min_liquidity, holdings_only=holdings_only,
        )
        if result is None:
            raise HTTPException(404, "Strategy is unavailable.")
        if run_id and not result["run"]:
            raise HTTPException(404, "Completed strategy run is unavailable.")
        modes = getattr(request.app.state, "market_modes", None)
        if modes and key in {"covered_call", "collar"} and result["run"] and result.get("ranking_state") != "historical_close":
            modes.annotate_page(get_user_id(request), result["run"]["opportunities"])
        return result
    return await run_in_threadpool(read, response, query)


def _size(book, key, lot):
    value = book.get(key)
    unit = book.get("depth_quantity_unit")
    if value is None or unit not in {"units", "lots"}:
        return None
    quantity = Decimal(value)
    return quantity * lot if unit == "lots" else quantity


def _pinned_evidence(run, row):
    payload = row["metrics"].get("analysis_quotes")
    if not payload:
        raise HTTPException(409, "This run predates saved analysis quotes. Select a newer ranking.")
    lots = row["metrics"]["lot_size"]
    contracts, quotes = [], []
    for leg, kind, label in zip(row["legs"], ("equity", "call"), ("stock", "call"), strict=True):
        quote = payload.get(label) or {}
        identifier = quote.get("instrument_id") or leg["instrument_id"]
        lot = lots if kind == "call" else 1
        contracts.append(MarketContract(
            instrument_id=identifier, underlying_id=f'NSE:{row["underlying"]}', kind=kind,
            identity_verified=True, lot_size=lot,
            expiry=date.fromisoformat(row["expiry"]) if kind == "call" else None,
            strike=row["metrics"]["strike"] if kind == "call" else None,
            basis="Saved Covered Call ranking leg", provenance=("PostgreSQL immutable strategy run",),
        ))
        book = quote.get("payload")
        if not book or not quote.get("observed_at"):
            continue
        try:
            quotes.append(MarketQuote(
                contract_id=identifier, observed_at=quote["observed_at"],
                exchange_timestamp=quote.get("exchange_timestamp"), last=book.get("ltp"),
                bid=book.get("bid"), ask=book.get("ask"),
                bid_quantity=_size(book, "bid_quantity", lot), ask_quantity=_size(book, "ask_quantity", lot),
                source=f'kotak-{quote["source"]}', provenance=("PostgreSQL immutable strategy run",),
            ))
        except (ValidationError, InvalidOperation):
            continue
    return StrategyMarketEvidence(
        observed_at=run["input_cutoff"], contracts=tuple(contracts), quotes=tuple(quotes),
        source="kotak-postgresql-ranking",
        completeness="complete" if len(quotes) == len(contracts) else "partial" if quotes else "unavailable",
        limitations=("Settlement and contract deliverables are unverified.",),
    )


@router.post("/{key}/runs/{run_id}/opportunities/{opportunity_id}/evidence")
def opportunity_evidence(request: Request, response: Response, reader: Reader,
                         key: Literal["covered_call"], run_id: UUID, opportunity_id: UUID):
    owner = get_user_id(request)

    def query():
        with connect(reader.dsn) as db:
            cached = fno_live_rankings.snapshot(db, reader.dsn, {"strategy_key": key}, datetime.now(UTC), {}, run_id)
            if cached:
                matches = [r for r in cached["opportunities"] if r["id"] == str(opportunity_id)]
                run = dict(cached, opportunities=matches) if matches else None
            else:
                run = read_completed_opportunity(db, key, run_id, opportunity_id)
            if run is None:
                raise HTTPException(404, "Saved strategy opportunity is unavailable.")
            row, = run["opportunities"]
        snapshot = _pinned_evidence(run, row)
        try:
            evidence = request.app.state.options_platform_store.save_market_evidence(owner, snapshot)
        except PlatformStoreBusyError:
            raise HTTPException(503, "Options storage is busy. Retry shortly.") from None
        return dict(evidence=evidence, underlying=row["underlying"], expiry=row["expiry"],
                    quantity=row["metrics"]["lot_size"])
    return read(response, query)


async def _broker_snapshot(request, owner):
    platform = request.app.state.options_platform_service
    agent = platform.agent

    def operation(deadline, check):
        service = agent.mcp.portfolio_service
        generation = agent.market.session_generation(owner)
        check()
        try:
            snapshot = service.fetch(owner, expected_generation=generation, deadline_monotonic=deadline)
            check()
            service.assert_generation(owner, generation, deadline_monotonic=deadline)
            return snapshot
        except Exception:
            # Retained observations must be from this same broker login and owner.
            from app.terminal.portfolio_contracts import PortfolioSnapshot
            records = platform.store.list_private_records(owner, "portfolio", limit=20)
            for record in records:
                if record.get("generation") == generation:
                    check()
                    service.assert_generation(owner, generation, deadline_monotonic=deadline)
                    return PortfolioSnapshot.model_validate(record["snapshot"])
            return None
    try:
        return await platform._admitted(owner, operation)
    except HTTPException:
        raise
    except Exception:
        return None


@router.get("/{key}/positions")
async def positions(request: Request, response: Response, reader: Reader,
                    key: Literal["covered_call"], account: Literal["paper", "broker"] = "paper"):
    owner = get_user_id(request)
    snapshot = await _broker_snapshot(request, owner) if account == "broker" else None

    def query():
        with connect(reader.dsn) as db:
            catalogue, market = position_market(db)
        if account == "paper":
            inventory = paper_inventory(request.app.state.store, owner, catalogue)
        elif snapshot is not None:
            inventory = broker_inventory(snapshot, catalogue)
        else:
            inventory = ([], [], ["broker_portfolio_unavailable"], None, False, False)
        now = datetime.now(UTC)
        market["nearest_lots"] = nearest_lots(catalogue, now)
        return reconcile_positions(account, inventory, market, now)
    return await run_in_threadpool(read, response, query)
