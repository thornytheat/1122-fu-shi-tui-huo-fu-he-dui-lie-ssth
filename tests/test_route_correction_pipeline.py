from returnscope.delivery import MODULES, application
from returnscope.pipeline import run, load_counter_statement


def test_route_correction_is_the_seventh_stage_with_real_evidence():
    result = run()
    assert MODULES[-1] == ('route_correction', '线路纠偏')
    assert len(result['stages']) == 7
    stage = result['stages'][6]
    assert stage['title'] == '线路纠偏'
    board = result['reconciliation']['route_correction']['route_board']
    # 拒收/串线线路先安排：有争议的浙-南/JX 排在最前，无争议的京-东/JX 靠后
    assert board[0]['route'] == '浙-南/JX' and board[0]['priority_first'] is True
    verdicts = {item['route']: item['verdict'] for item in board}
    assert verdicts['京-东/JX'] == '正常发运'
    # 广西换货店没有可核实结案样本，保留原方案转人工，且不参与自动停发/限域
    assert verdicts['广西-换货店/JX'] == '人工保留原方案'


def test_only_contested_parcels_are_quarantined_on_sample_routes():
    result = run()
    records = result['stages'][6]['records']
    parcels = [row for row in records if 'kind' not in row]
    for row in parcels:
        if not row['contested']:
            assert row['state'] == '正常流转'
        else:
            assert row['state'] in {'争议隔离复检', '争议隔离排队', '争议隔离待复检', '人工保留原方案'}
    # 四个争议包裹（3 拒收 + 1 串线）在样本充足门店都拿到复检位
    rechecked = [row for row in parcels if row['state'] == '争议隔离复检']
    assert len(rechecked) == 4


def test_work_order_ledger_is_idempotent_and_only_covers_contested_parcels():
    result = run()
    ledger = result['reconciliation']['route_correction']
    totals = ledger['work_order_totals']
    assert totals['OPEN'] == 5 and totals['KEPT_OPEN'] == 0
    assert totals['CLOSED'] == 0 and totals['SUPERSEDED'] == 0
    orders = ledger['work_orders']
    assert len(orders) == 5
    assert all(order['batch_id'] == 'B-NEXT-SHIFT' for order in orders)
    # 同批重跑：全部保留为未完结，不新增工单
    from returnscope.route_correction import reconcile_work_orders
    from returnscope.route_correction.contracts import parse_route_parcel
    raw = load_counter_statement()
    from returnscope.pipeline import build_route_parcels
    from returnscope import parcel_scan
    scans = parcel_scan.evaluate(raw['scans'], statement_close=140)
    parcels = [parse_route_parcel(row) for row in build_route_parcels(scans, raw['requests'])]
    rerun = reconcile_work_orders(orders, parcels, batch_id='B-NEXT-SHIFT')
    assert len(rerun) == 5 and {order['status'] for order in rerun} == {'KEPT_OPEN'}


def test_route_scheduling_is_independent_of_desk_capacity():
    first, second = run(1), run(12)
    key = 'route_correction'
    assert first['reconciliation'][key] == second['reconciliation'][key]


def test_route_stage_served_over_http_with_run_fingerprint():
    client = application.test_client()
    overview = client.get('/api/overview').get_json()
    assert len(overview['stages']) == len(MODULES)
    stage = client.get('/api/stages/route_correction').get_json()
    assert stage['run_id'] == overview['run_id']
    assert stage['title'] == '线路纠偏'
