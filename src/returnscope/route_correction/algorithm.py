from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict

from .contracts import ClosedCase, RouteParcel


def windowed_closed_cases(cases, as_of):
    """只保留已复核且在当前评分窗口内结单的样本，结单时刻之后的未来信息一律剔除。"""
    grouped = defaultdict(set)
    exclusions = defaultdict(int)
    for case in cases:
        if not case.reviewed:
            exclusions['PENDING_INSPECTION'] += 1
        elif not case.arrival <= case.closed <= as_of:
            exclusions['CLOSED_OUTSIDE_WINDOW'] += 1
        else:
            grouped[case.shop, case.rma].add(case)
    usable = []
    for key, versions in sorted(grouped.items()):
        if len(versions) > 1:
            exclusions['OUTCOME_DISAGREEMENT'] += 1
        else:
            usable.extend(versions)
    return usable, dict(exclusions)


def store_evidence(cases, as_of, minimum_closed):
    """按门店汇总可核实的结案证据；窗口外样本不进入充分性，也不进入任何评分。"""
    usable, exclusions = windowed_closed_cases(cases, as_of)
    by_store = defaultdict(list)
    for case in usable:
        by_store[case.shop].append(case)
    evidence = {}
    for shop, rows in by_store.items():
        closed = len(rows)
        observed = sum(case.mismatch for case in rows)
        evidence[shop] = {
            'closed_cases': closed,
            'observed_mismatches': observed,
            'observed_mismatch_rate': observed / closed,
            'sample_sufficient': closed >= minimum_closed,
        }
    return evidence, exclusions


def is_contested(parcel):
    return parcel.scan_rejected or parcel.misrouted


def contested_reasons(parcel):
    reasons = []
    if parcel.scan_rejected:
        reasons.append('SCAN_REJECTED')
    if parcel.misrouted:
        reasons.append('MISROUTED_LABEL')
    return reasons


def route_priority(routes):
    """拒收/串线线路先安排：先争议线路，再按争议暴露额、线路总暴露额排序。"""
    return sorted(
        routes,
        key=lambda route: (
            not route['has_contested'],
            -route['contested_cents'],
            -route['total_cents'],
            route['shop'],
            route['carrier'],
        ),
    )


def build_routes(parcels):
    grouped = defaultdict(list)
    for parcel in parcels:
        grouped[parcel.shop, parcel.carrier].append(parcel)
    routes = []
    for (shop, carrier), items in grouped.items():
        contested = [parcel for parcel in items if is_contested(parcel)]
        routes.append({
            'shop': shop,
            'carrier': carrier,
            'parcels': sorted(items, key=lambda parcel: (-parcel.amount, parcel.rma)),
            'has_contested': bool(contested),
            'contested_cents': sum(parcel.amount for parcel in contested),
            'total_cents': sum(parcel.amount for parcel in items),
        })
    return route_priority(routes)


def schedule(parcels, closed_cases, *, as_of, recheck_capacity, high_exposure_cents, minimum_closed):
    if type(recheck_capacity) is not int or recheck_capacity < 1:
        raise ValueError('INVALID_ROUTE_POLICY')
    if type(high_exposure_cents) is not int or high_exposure_cents < 1:
        raise ValueError('INVALID_ROUTE_POLICY')
    if as_of < 0 or minimum_closed < 1:
        raise ValueError('INVALID_ROUTE_POLICY')
    evidence, exclusions = store_evidence(closed_cases, as_of, minimum_closed)
    slots = recheck_capacity
    parcel_rows = []
    route_board = []
    for route in build_routes(parcels):
        shop, carrier = route['shop'], route['carrier']
        profile = evidence.get(shop)
        sufficient = bool(profile and profile['sample_sufficient'])
        closed_count = profile['closed_cases'] if profile else 0
        mismatch_rate = profile['observed_mismatch_rate'] if profile else None
        contested = [parcel for parcel in route['parcels'] if is_contested(parcel)]
        high_unresolved = 0
        high_waiting = 0
        low_waiting = 0
        allocated = 0
        for parcel in route['parcels']:
            base = asdict(parcel) | {
                'route': f'{shop}/{carrier}',
                'contested': is_contested(parcel),
                'closed_cases_used': closed_count if sufficient else None,
                'observed_mismatch_rate': round(mismatch_rate, 4) if sufficient else None,
            }
            if not is_contested(parcel):
                parcel_rows.append(base | {
                    'state': '正常流转',
                    'reason': 'UNCONTESTED_PARCEL',
                    'recheck_slot': None,
                    'route_verdict': '人工保留原方案' if not sufficient else None,
                })
                continue
            if not sufficient:
                # 结案样本不足：不做自动裁决，保留原方案转人工，杜绝未来信息进入当前评分。
                parcel_rows.append(base | {
                    'state': '人工保留原方案',
                    'reason': 'INSUFFICIENT_CLOSED_CASES',
                    'recheck_slot': None,
                    'route_verdict': '人工保留原方案',
                })
                continue
            if parcel.amount >= high_exposure_cents and slots <= 0:
                high_unresolved += parcel.amount
                high_waiting += 1
                parcel_rows.append(base | {
                    'state': '争议隔离待复检',
                    'reason': 'RECHECK_QUEUE_HIGH_EXPOSURE',
                    'recheck_slot': None,
                    'route_verdict': None,
                })
                continue
            if slots <= 0:
                low_waiting += 1
                parcel_rows.append(base | {
                    'state': '争议隔离排队',
                    'reason': 'RECHECK_CAPACITY_QUEUE',
                    'recheck_slot': None,
                    'route_verdict': None,
                })
                continue
            slots -= 1
            allocated += 1
            parcel_rows.append(base | {
                'state': '争议隔离复检',
                'reason': '+'.join(contested_reasons(parcel)),
                'recheck_slot': recheck_capacity - slots,
                'route_verdict': None,
            })
        if not sufficient:
            verdict = '人工保留原方案'
            reason = 'INSUFFICIENT_CLOSED_CASES'
        elif high_unresolved:
            # 未查清的高额暴露不能随线路恢复放行：按可核实范围整条线路停发。
            verdict = '整条线路停发'
            reason = 'UNRESOLVED_HIGH_EXPOSURE'
        elif contested:
            # 只有争议包裹被隔离，其余包裹照常流转，线路限域继续，绝不误停整店。
            verdict = '限域继续'
            reason = 'CONTESTED_PARCELS_ISOLATED'
        else:
            verdict = '正常发运'
            reason = 'NO_ROUTE_DISPUTE'
        route_board.append({
            'shop': shop,
            'carrier': carrier,
            'route': f'{shop}/{carrier}',
            'priority_first': route['has_contested'],
            'parcels': len(route['parcels']),
            'contested_parcels': len(contested),
            'allocated_rechecks': allocated,
            'queued_contested': low_waiting + high_waiting,
            'high_exposure_waiting': high_waiting,
            'high_exposure_unresolved_cents': high_unresolved,
            'low_exposure_waiting': low_waiting,
            'total_cents': route['total_cents'],
            'contested_cents': route['contested_cents'],
            'closed_cases_used': closed_count if sufficient else None,
            'observed_mismatch_rate': round(mismatch_rate, 4) if sufficient else None,
            'sample_sufficient': sufficient,
            'verdict': verdict,
            'reason': reason,
        })
    return {
        'parcel_schedule': parcel_rows,
        'route_board': route_board,
        'store_evidence': [
            {'shop': shop, **profile}
            for shop, profile in sorted(evidence.items())
        ],
        'exclusions': exclusions,
        'recheck_capacity': recheck_capacity,
        'recheck_remaining': slots,
        'as_of': as_of,
    }


def calculate(parcels, closed_cases, *, as_of, recheck_capacity=6, high_exposure_cents=40000, minimum_closed=5):
    return schedule(
        parcels,
        closed_cases,
        as_of=as_of,
        recheck_capacity=recheck_capacity,
        high_exposure_cents=high_exposure_cents,
        minimum_closed=minimum_closed,
    )
