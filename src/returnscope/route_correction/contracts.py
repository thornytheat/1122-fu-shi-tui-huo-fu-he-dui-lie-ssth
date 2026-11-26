from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any


class InvalidRow(ValueError):
    def __init__(self, field: str, code: str):
        super().__init__(f'{field}: {code}')
        self.field = field
        self.code = code


def number(row: Mapping, key: str, low: float, high: float, field: str) -> float:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise InvalidRow(field, 'EXPECTED_NUMBER')
    if not low <= value <= high or not math.isfinite(value):
        raise InvalidRow(field, 'OUT_OF_RANGE')
    return float(value)


def integer(row: Mapping, key: str, low: int, high: int, field: str) -> int:
    value = row.get(key)
    if type(value) is not int:
        raise InvalidRow(field, 'EXPECTED_INTEGER')
    if not low <= value <= high:
        raise InvalidRow(field, 'OUT_OF_RANGE')
    return value


def text(row: Mapping, key: str, field: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InvalidRow(field, 'EXPECTED_NONEMPTY_TEXT')
    if len(value.strip()) > 80:
        raise InvalidRow(field, 'TEXT_TOO_LONG')
    return value.strip()


def flag(row: Mapping, key: str, field: str) -> bool:
    value = row.get(key)
    if type(value) is not bool:
        raise InvalidRow(field, 'EXPECTED_FLAG')
    return value


@dataclass(frozen=True, slots=True)
class RouteParcel:
    rma: str
    shop: str
    carrier: str
    parcel_key: str
    amount: int
    arrival: int
    scan_rejected: bool
    misrouted: bool


@dataclass(frozen=True, slots=True)
class ClosedCase:
    rma: str
    shop: str
    score: float
    amount: int
    mismatch: bool
    reviewed: bool
    arrival: int
    closed: int


def parse_route_parcel(values: Mapping[str, Any]) -> RouteParcel:
    if not isinstance(values, Mapping):
        raise InvalidRow('route_correction', 'EXPECTED_OBJECT')
    return RouteParcel(
        rma=text(values, 'rma', 'route_correction.rma'),
        shop=text(values, 'shop', 'route_correction.shop'),
        carrier=text(values, 'carrier', 'route_correction.carrier'),
        parcel_key=text(values, 'parcel_key', 'route_correction.parcel_key'),
        amount=integer(values, 'amount', 0, 1000000, 'route_correction.amount'),
        arrival=integer(values, 'arrival', 0, 10000000, 'route_correction.arrival'),
        scan_rejected=flag(values, 'scan_rejected', 'route_correction.scan_rejected'),
        misrouted=flag(values, 'misrouted', 'route_correction.misrouted'),
    )


def parse_closed_case(values: Mapping[str, Any]) -> ClosedCase:
    if not isinstance(values, Mapping):
        raise InvalidRow('route_correction', 'EXPECTED_OBJECT')
    return ClosedCase(
        rma=text(values, 'rma', 'route_correction.rma'),
        shop=text(values, 'shop', 'route_correction.shop'),
        score=number(values, 'score', 0, 1, 'route_correction.score'),
        amount=integer(values, 'amount', 1, 1000000, 'route_correction.amount'),
        mismatch=flag(values, 'mismatch', 'route_correction.mismatch'),
        reviewed=flag(values, 'reviewed', 'route_correction.reviewed'),
        arrival=integer(values, 'arrival', 0, 10000000, 'route_correction.arrival'),
        closed=integer(values, 'closed', 0, 10000000, 'route_correction.closed'),
    )
