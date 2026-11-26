from __future__ import annotations

from hashlib import sha1

from .algorithm import is_contested


def work_order_id(batch_id, parcel):
    """同一批次同一包裹（线路+面单+授权）的工单编号稳定，保证重跑不新增工单。"""
    identity = (batch_id, parcel.shop, parcel.carrier, parcel.parcel_key, parcel.rma)
    return 'WO-' + sha1('|'.join(identity).encode()).hexdigest()[:12].upper()


def open_orders(parcels, batch_id):
    """当前批次只会为有争议的包裹开工单；无争议包裹不占用复检与工单资源。"""
    orders = []
    for parcel in parcels:
        if not is_contested(parcel):
            continue
        reasons = []
        if parcel.scan_rejected:
            reasons.append('SCAN_REJECTED')
        if parcel.misrouted:
            reasons.append('MISROUTED_LABEL')
        orders.append({
            'work_order_id': work_order_id(batch_id, parcel),
            'batch_id': batch_id,
            'rma': parcel.rma,
            'shop': parcel.shop,
            'carrier': parcel.carrier,
            'route': f'{parcel.shop}/{parcel.carrier}',
            'parcel_key': parcel.parcel_key,
            'amount_cents': parcel.amount,
            'reasons': reasons,
        })
    return orders


def reconcile_work_orders(previous, current_parcels, *, batch_id):
    """同批重跑：不新增工单；修正后旧项失效（SUPERSEDED），未完结项保留（KEPT_OPEN）。

    仅对同一批次做对账。历史批次的已结/已失效工单原样保留，不被新批次改写。
    """
    current = {order['work_order_id']: order for order in open_orders(current_parcels, batch_id)}
    ledger = []
    for order in previous:
        record = dict(order)
        if order.get('batch_id') != batch_id or order.get('status') in ('CLOSED', 'SUPERSEDED'):
            ledger.append(record)
            continue
        if order['work_order_id'] in current:
            record['status'] = 'KEPT_OPEN'
        else:
            record['status'] = 'SUPERSEDED'
        ledger.append(record)
    previous_ids = {order['work_order_id'] for order in previous}
    for order_id, order in current.items():
        if order_id not in previous_ids:
            ledger.append(order | {'status': 'OPEN'})
    return ledger


def summarize_ledger(ledger):
    counts = {'OPEN': 0, 'KEPT_OPEN': 0, 'CLOSED': 0, 'SUPERSEDED': 0}
    for order in ledger:
        counts[order['status']] = counts.get(order['status'], 0) + 1
    return counts
