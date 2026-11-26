from returnscope.route_correction import (
    open_orders,
    reconcile_work_orders,
    summarize_ledger,
    work_order_id,
)
from returnscope.route_correction.contracts import parse_route_parcel


def parcel(name, shop='S1', carrier='JX', *, rejected=False, misrouted=False, amount=42000):
    return parse_route_parcel(dict(rma=name, shop=shop, carrier=carrier, parcel_key=f'JX:{name}',
                                   amount=amount, arrival=90, scan_rejected=rejected, misrouted=misrouted))


BATCH = 'B-20261126'


def test_only_contested_parcels_open_work_orders_with_stable_ids():
    parcels = [parcel('R1', rejected=True), parcel('R2', misrouted=True), parcel('C1')]
    orders = open_orders(parcels, BATCH)
    assert [order['rma'] for order in orders] == ['R1', 'R2']
    assert orders[0]['work_order_id'] == work_order_id(BATCH, parcels[0])
    assert open_orders(parcels, BATCH) == orders  # 同批重跑编号与内容稳定


def test_same_batch_rerun_creates_no_new_work_orders():
    parcels = [parcel('R1', rejected=True), parcel('R2', misrouted=True)]
    first = [order | {'status': 'OPEN'} for order in open_orders(parcels, BATCH)]
    rerun = reconcile_work_orders(first, parcels, batch_id=BATCH)
    assert len(rerun) == 2
    assert {order['status'] for order in rerun} == {'KEPT_OPEN'}  # 未完项保留
    assert summarize_ledger(rerun)['KEPT_OPEN'] == 2


def test_corrected_item_supersedes_old_order_while_open_items_remain():
    initial_parcels = [parcel('R1', rejected=True), parcel('R2', misrouted=True)]
    previous = [order | {'status': 'OPEN'} for order in open_orders(initial_parcels, BATCH)]
    corrected_parcels = [parcel('R2', misrouted=True)]  # R1 已修正，争议消失
    ledger = reconcile_work_orders(previous, corrected_parcels, batch_id=BATCH)
    status = {order['rma']: order['status'] for order in ledger}
    assert status == {'R1': 'SUPERSEDED', 'R2': 'KEPT_OPEN'}
    assert summarize_ledger(ledger) == {'OPEN': 0, 'KEPT_OPEN': 1, 'CLOSED': 0, 'SUPERSEDED': 1}


def test_newly_detected_dispute_is_added_without_duplicating_existing_orders():
    previous = [order | {'status': 'OPEN'} for order in open_orders([parcel('R1', rejected=True)], BATCH)]
    current = [parcel('R1', rejected=True), parcel('R3', misrouted=True)]
    ledger = reconcile_work_orders(previous, current, batch_id=BATCH)
    status = {order['rma']: order['status'] for order in ledger}
    assert status == {'R1': 'KEPT_OPEN', 'R3': 'OPEN'}


def test_other_batches_and_finished_orders_are_never_rewritten():
    old_id = work_order_id('B-OLD', parcel('OLD', rejected=True))
    previous = [
        {'work_order_id': old_id, 'batch_id': 'B-OLD', 'rma': 'OLD', 'shop': 'S1', 'carrier': 'JX',
         'route': 'S1/JX', 'parcel_key': 'JX:OLD', 'amount_cents': 42000,
         'reasons': ['SCAN_REJECTED'], 'status': 'CLOSED'},
    ]
    ledger = reconcile_work_orders(previous, [parcel('R1', rejected=True)], batch_id=BATCH)
    assert ledger[0]['status'] == 'CLOSED' and ledger[0]['batch_id'] == 'B-OLD'
    assert ledger[1]['status'] == 'OPEN' and ledger[1]['batch_id'] == BATCH


def test_different_routes_get_distinct_work_orders_even_with_same_rma():
    left = parcel('R1', shop='S1', carrier='JX', misrouted=True)
    right = parcel('R1', shop='S2', carrier='JX', misrouted=True)
    assert work_order_id(BATCH, left) != work_order_id(BATCH, right)
