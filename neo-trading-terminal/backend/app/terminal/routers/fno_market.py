"""Authenticated PostgreSQL market-data reads."""
from datetime import date
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.terminal.fno_read_service import FnoReadService
from .options_agent import get_user_id

router = APIRouter(prefix="/market")
Underlying = Annotated[str, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.&-]+$")]


def market_reader(request: Request):
    get_user_id(request)
    dsn = request.app.state.config.database_url
    if dsn is None:
        raise HTTPException(503, "Stored market data is unavailable.")
    return FnoReadService(dsn.get_secret_value())


Reader = Annotated[FnoReadService, Depends(market_reader)]


def read(response, action, *args):
    response.headers["Cache-Control"] = "no-store"
    try:
        return action(*args)
    except psycopg.Error:
        raise HTTPException(503, "Stored market data is unavailable.") from None


@router.get("/status")
def status(response: Response, reader: Reader):
    return read(response, reader.status)


@router.get("/expiries")
def expiries(response: Response, reader: Reader, underlying: Underlying):
    return read(response, reader.expiries, underlying.upper())


@router.get("/chain")
def chain(response: Response, reader: Reader, underlying: Underlying, expiry: date):
    result = read(response, reader.chain, underlying.upper(), expiry)
    if not result["contracts"]:
        raise HTTPException(404, "No active chain for this underlying and expiry.")
    return result
