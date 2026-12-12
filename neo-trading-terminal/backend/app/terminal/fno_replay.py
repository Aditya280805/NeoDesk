"""Replay user-defined option legs against shared minute samples."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, model_validator


class Leg(BaseModel):
    instrument: str = Field(min_length=1, max_length=160)
    side: Literal["long", "short"]
    units: int = Field(ge=1, le=1000000)


class Rules(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    legs: list[Leg] = Field(min_length=1, max_length=8)
    max_entry_debit: Decimal | None = Field(default=None, max_digits=20, decimal_places=4)

    @model_validator(mode="after")
    def unique_legs(self):
        if len({leg.instrument for leg in self.legs}) != len(self.legs):
            raise ValueError("Choose each instrument once")
        return self


class Replay(BaseModel):
    rules: Rules
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def window(self):
        if not timedelta() < self.end - self.start <= timedelta(days=7):
            raise ValueError("Choose a window up to seven days")
        return self


class ArchiveReplay(BaseModel):
    """Replay over the NSE daily archive: one sample per trading day (the close), up to five years."""
    rules: Rules
    start: date
    end: date

    @model_validator(mode="after")
    def window(self):
        if not timedelta() < self.end - self.start <= timedelta(days=5 * 366):
            raise ValueError("Choose a window up to five years")
        if any(len(leg.instrument.split(":")) not in (1, 3) for leg in self.rules.legs):
            raise ValueError("Pick instruments from the NSE daily archive")
        return self


def simulate(body, rows):
    from itertools import groupby
    entry = exit_mark = signal = None
    matched = 0
    for minute, group in groupby(rows, key=lambda r: r["sampled_at"]):
        mark = price_legs(body.rules, group)
        if mark is not None:
            debit, credit = mark
            matched += 1
            if entry is not None:
                exit_mark = (minute, credit)
            elif signal is not None:
                entry = (minute, debit)
            elif body.rules.max_entry_debit is None or debit <= body.rules.max_entry_debit:
                signal = minute
    return dict(matched_minutes=matched, signal_at=signal, entry=entry, exit_mark=exit_mark,
                gross_pnl_inr=exit_mark[1] - entry[1] if exit_mark else None)


def price_legs(rules, rows):
    book = {r["instrument_id"]: r["payload"] for r in rows}
    debit = credit = Decimal(0)
    for leg in rules.legs:
        prices = book.get(leg.instrument) or {}
        try:
            bid, ask = Decimal(str(prices.get("bid"))), Decimal(str(prices.get("ask")))
        except InvalidOperation:
            return None
        if not (bid.is_finite() and ask.is_finite() and 0 < bid <= ask):
            return None
        if leg.side == "long":
            debit += ask * leg.units
            credit += bid * leg.units
        else:
            debit -= bid * leg.units
            credit -= ask * leg.units
    return debit, credit
