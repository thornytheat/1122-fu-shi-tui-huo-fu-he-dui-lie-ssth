import pytest

from returnscope.route_correction import evaluate
from returnscope.route_correction.algorithm import store_evidence
from returnscope.route_correction.contracts import parse_closed_case, parse_route_parcel


def parcel(name, shop='S1', carrier='JX', *, amount=10000, rejected=False, misrouted=False, **changes):
    return dict(rma=name, shop=shop, carrier=carrier, parcel_key=f'JX:{name}', amount=amount,
                arrival=90, scan_rejected=rejected, misrouted=misrouted) | changes


def case(name, shop='S1', *, closed=120, mismatch=False, reviewed=True, arrival=100, **changes):
    return dict(rma=name, shop=shop, score=.7, amount=5000, mismatch=mismatch,
                reviewed=reviewed, arrival=arrival, closed=closed) | changes


def supported_cases(shop='S1', count=5):
    return [case(f'H{i}', shop=shop, closed=100 + i, mismatch=(i == 0)) for i in range(count)]


def run(parcels, cases=None, **options):
    defaults = dict(as_of=140, recheck_capacity=6, high_exposure_cents=40000, minimum_closed=5)
    defaults.update(options)
    return evaluate(parcels, cases if cases is not None else supported_cases(), **defaults)


def board(result, shop='S1', carrier='JX'):
    return next(item for item in result['route_board'] if item['shop'] == shop and item['carrier'] == carrier)


def row(result, name):
    return next(item for item in result['records'] if item['rma'] == name)


def test_rejected_and_misrouted_routes_are_scheduled_first():  # TRAP-61
    clean_route = [parcel('C1', shop='S2', amount=90000)]
    contested_route = [parcel('R1', shop='S1', rejected=True, amount=1000), parcel('R2', shop='S1', amount=2000)]
    result = run(clean_route + contested_route, supported_cases('S1') + supported_cases('S2'))
    assert result['route_board'][0]['route'] == 'S1/JX'
    assert result['route_board'][0]['priority_first'] is True
    assert row(result, 'R2')['state'] == '正常流转'  # 同线无争议包裹不被连带隔离


def test_only_contested_parcels_are_quarantined_on_a_limited_route():
    parcels = [parcel('R1', rejected=True), parcel('R2', misrouted=True), parcel('C1'), parcel('C2')]
    result = run(parcels)
    assert board(result)['verdict'] == '限域继续'
    assert {row(result, name)['state'] for name in ('R1', 'R2')} == {'争议隔离复检'}
    assert {row(result, name)['state'] for name in ('C1', 'C2')} == {'正常流转'}
    assert board(result)['contested_parcels'] == 2 and board(result)['allocated_rechecks'] == 2


def test_insufficient_cases_keep_original_plan_and_never_read_future_outcomes():  # TRAP-62
    future_mismatch = case('F1', shop='S9', closed=141, mismatch=True)
    pending = case('P1', shop='S9', closed=130, reviewed=False)
    parcels = [parcel('R1', shop='S9', rejected=True, amount=42000)]
    result = run(parcels, [future_mismatch, pending], minimum_closed=2)
    item = row(result, 'R1')
    assert item['state'] == '人工保留原方案' and item['reason'] == 'INSUFFICIENT_CLOSED_CASES'
    assert item['closed_cases_used'] is None and item['observed_mismatch_rate'] is None
    assert board(result, 'S9')['verdict'] == '人工保留原方案'
    assert result['exclusions'] == {'PENDING_INSPECTION': 1, 'CLOSED_OUTSIDE_WINDOW': 1}
    # 翻转窗口外的未来标签不改变当前裁决，证明没有未来信息泄漏
    flipped = run(parcels, [case('F1', shop='S9', closed=141, mismatch=False), pending], minimum_closed=2)
    assert flipped['route_board'] == result['route_board'] and flipped['records'] == result['records']


def test_exact_as_of_close_is_usable_but_later_closes_are_excluded():
    cases = [case('H0', closed=140), case('H1', closed=141)]
    evidence, exclusions = store_evidence([parse_closed_case(item) for item in cases], 140, minimum_closed=1)
    assert evidence['S1']['closed_cases'] == 1
    assert exclusions == {'CLOSED_OUTSIDE_WINDOW': 1}


def test_unresolved_high_exposure_holds_parcel_and_suspends_route_not_store():  # TRAP-63/64
    parcels = [
        parcel('H1', shop='S1', carrier='JX', rejected=True, amount=45000),
        parcel('H2', shop='S1', carrier='JX', misrouted=True, amount=46000),
        parcel('OK', shop='S1', carrier='YD', amount=30000),
    ]
    result = run(parcels, recheck_capacity=1)
    jx = board(result, 'S1', 'JX')
    yd = board(result, 'S1', 'YD')
    assert jx['verdict'] == '整条线路停发' and jx['reason'] == 'UNRESOLVED_HIGH_EXPOSURE'
    # 金额最高的争议件先占复检位，未解决的次高额暴露仍触发整条线路停发
    assert jx['high_exposure_unresolved_cents'] == 45000
    assert row(result, 'H1')['state'] == '争议隔离待复检'
    assert row(result, 'H2')['state'] == '争议隔离复检'
    assert yd['verdict'] == '正常发运'  # 同店另一承运商线路不被误停


def test_multiple_unresolved_high_exposure_parcels_all_count_and_hold():
    parcels = [parcel(f'H{i}', amount=41000 + i, rejected=True) for i in range(3)]
    result = run(parcels, recheck_capacity=1)
    board_item = board(result)
    assert board_item['verdict'] == '整条线路停发'
    assert board_item['high_exposure_waiting'] == 2
    assert board_item['queued_contested'] == 2
    # 降序后最高额 41002 占唯一复检位，41000、41001 未解决
    assert board_item['high_exposure_unresolved_cents'] == 41000 + 41001
    assert sum(1 for item in result['records'] if item['state'] == '争议隔离待复检') == 2


def test_low_exposure_contested_queues_but_route_continues_limited():
    parcels = [parcel(f'R{i}', rejected=True, amount=1000 + i) for i in range(3)]
    result = run(parcels, recheck_capacity=1)
    assert board(result)['verdict'] == '限域继续'
    waiting = [item for item in result['records'] if item['state'] == '争议隔离排队']
    assert [item['reason'] for item in waiting] == ['RECHECK_CAPACITY_QUEUE'] * 2
    assert result['recheck_remaining'] == 0 and board(result)['low_exposure_waiting'] == 2


def test_contested_reasons_are_recorded_on_recheck_slot():
    result = run([parcel('R1', rejected=True, misrouted=True)])
    item = row(result, 'R1')
    assert item['reason'] == 'SCAN_REJECTED+MISROUTED_LABEL' and item['recheck_slot'] == 1


def test_clean_route_has_no_dispute_and_consumes_no_capacity():
    result = run([parcel('C1'), parcel('C2')], recheck_capacity=1)
    assert board(result)['verdict'] == '正常发运'
    assert result['recheck_remaining'] == 1


def test_conflicting_outcome_versions_are_excluded_from_evidence():
    cases = supported_cases() + [case('H0', amount=9999)]
    result = run([parcel('C1')], cases)
    assert result['exclusions'].get('OUTCOME_DISAGREEMENT') == 1
    assert result['store_evidence'][0]['closed_cases'] == 4


def test_invalid_policy_settings_are_rejected():
    for options in ({'recheck_capacity': 0}, {'high_exposure_cents': 0}, {'minimum_closed': 0}, {'as_of': -1}):
        with pytest.raises(ValueError, match='INVALID_ROUTE_POLICY'):
            run([parcel('C1')], **options)


def test_malformed_rows_are_isolated_with_field_codes():
    result = evaluate([parcel('R1') | {'amount': -5}, parcel('C1')], supported_cases(),
                      as_of=140, recheck_capacity=6, high_exposure_cents=40000, minimum_closed=5)
    assert result['accepted_count'] == 1 and result['rejected_count'] == 1
    assert result['errors'][0]['field'] == 'route_correction.amount'
    assert result['errors'][0]['code'] == 'OUT_OF_RANGE'


def test_boolean_is_not_accepted_as_numeric_amount():
    with pytest.raises(ValueError, match='EXPECTED_INTEGER'):
        parse_route_parcel(parcel('R1') | {'amount': True})
