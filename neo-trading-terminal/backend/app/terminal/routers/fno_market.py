"""Authenticated PostgreSQL market-data reads."""
from datetime import date
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.terminal.fno_read_service import FnoReadService
from .options_agent import get_user_id
from ..options_snapshot import OptionsContext
from ..options_platform_store import PlatformConflictError, PlatformStoreBusyError

router = APIRouter(prefix="/market")
Underlying = Annotated[str, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.&-]+$")]


def require_fno_dashboard(config):
    if not getattr(config, "fno_dashboard_enabled", True):
        raise HTTPException(404, "Stored F&O dashboard is disabled.")


def market_reader(request: Request):
    get_user_id(request)
    config = request.app.state.config
    require_fno_dashboard(config)
    dsn = config.database_url
    if dsn is None:
        raise HTTPException(503, "Market storage is not configured. Start NeoDesk with run-local.ps1 or configure DATABASE_URL.")
    return FnoReadService(dsn.get_secret_value())


Reader = Annotated[FnoReadService, Depends(market_reader)]


def read(response, action, *args):
    response.headers["Cache-Control"] = "no-store"
    try:
        return action(*args)
    except psycopg.Error:
        raise HTTPException(503, "Cannot read saved quotes. Check PostgreSQL and F&O migrations, then refresh.") from None


@router.get("/status")
def status(request: Request, response: Response):
    get_user_id(request)
    config = request.app.state.config
    require_fno_dashboard(config)
    if config.database_url is None and getattr(config, "market_data_source", None) == "sample":
        response.headers["Cache-Control"] = "no-store"
        return {"state": "sample", "source": "sample", "session_state": "unknown",
                "coverage": {"eligible": 0, "fresh": 0}}
    return read(response, market_reader(request).status)


@router.get("/expiries")
def expiries(response: Response, reader: Reader, underlying: Underlying):
    return read(response, reader.expiries, underlying.upper())


@router.get("/chain")
def chain(response: Response, reader: Reader, underlying: Underlying, expiry: date):
    result = read(response, reader.chain, underlying.upper(), expiry)
    if not result["contracts"]:
        raise HTTPException(404, "No active chain for this underlying and expiry.")
    return result


@router.post("/evidence")
def evidence(request: Request, response: Response, reader: Reader, context: OptionsContext):
    owner = get_user_id(request)
    if context.exchange != "nse_fo":
        raise HTTPException(422, "Stored evidence supports NSE F&O.")
    try:
        expiry = date.fromisoformat(context.expiry) if context.expiry else None
        snapshot = read(response, reader.evidence, context.underlying, expiry)
    except ValueError as error:
        raise HTTPException(422, "Use an ISO expiry and a chain with at most 500 contracts.") from error
    if snapshot is None:
        raise HTTPException(404, "No active stored option chain for this selection.")
    try:
        return request.app.state.options_platform_store.save_market_evidence(owner, snapshot)
    except PlatformStoreBusyError:
        raise HTTPException(503, "Options storage is busy. Retry shortly.", headers={"Retry-After": "1"}) from None
    except PlatformConflictError:
        raise HTTPException(409, "Immutable evidence identity conflicts.") from None
