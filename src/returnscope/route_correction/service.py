from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from .algorithm import calculate
from .contracts import (
    ClosedCase,
    InvalidRow,
    RouteParcel,
    parse_closed_case,
    parse_route_parcel,
)


@dataclass(frozen=True, slots=True)
class RouteCorrectionRejection:
    line: int
    field: str
    code: str


def validate(
    parcels: Iterable[Mapping[str, Any]],
    closed_cases: Iterable[Mapping[str, Any]],
) -> tuple[list[RouteParcel], list[ClosedCase], list[RouteCorrectionRejection]]:
    accepted_parcels = []
    rejected = []
    for line, raw in enumerate(parcels, 1):
        try:
            accepted_parcels.append(parse_route_parcel(raw))
        except InvalidRow as issue:
            rejected.append(RouteCorrectionRejection(line, issue.field, issue.code))
    accepted_cases = []
    for line, raw in enumerate(closed_cases, 1):
        try:
            accepted_cases.append(parse_closed_case(raw))
        except InvalidRow as issue:
            rejected.append(RouteCorrectionRejection(line, issue.field, issue.code))
    return accepted_parcels, accepted_cases, rejected


def evaluate(
    parcels: Iterable[Mapping[str, Any]],
    closed_cases: Iterable[Mapping[str, Any]],
    **options,
) -> dict:
    """计算次班门店—承运商线路纠偏排程，逐行隔离字段错误，保留原因码和行号。"""
    accepted_parcels, accepted_cases, rejected = validate(parcels, closed_cases)
    outcome = calculate(accepted_parcels, accepted_cases, **options)
    return {
        'records': outcome['parcel_schedule'],
        'route_board': outcome['route_board'],
        'store_evidence': outcome['store_evidence'],
        'exclusions': outcome['exclusions'],
        'recheck_capacity': outcome['recheck_capacity'],
        'recheck_remaining': outcome['recheck_remaining'],
        'as_of': outcome['as_of'],
        'accepted_count': len(accepted_parcels),
        'rejected_count': len(rejected),
        'errors': [asdict(error) for error in rejected],
    }


from .work_order_ledger import open_orders, reconcile_work_orders, summarize_ledger, work_order_id
