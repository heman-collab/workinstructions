from copy import deepcopy
import json

import pytest

from engineering_calculation_engine import FlowQuantityCalculator
from route_state_planner import RouteStatePlanner, key


def q(value, unit='kg', **kw):
    return dict(value=value, unit=unit, **kw)


def op(ident, part='part', route='route', dependencies=None, **kw):
    return dict(operation_id=ident, part_id=part, route_id=route, name='Form material',
                dependencies=dependencies or [], requirements={}, **kw)


def state(ident, unit='kg', part='part', external=False):
    return dict(state_id=ident, part_id=part, quantity_basis=dict(unit=unit, basis='total_for_selection'),
                external_supply=external)


def flow(operation, inputs, outputs, kind='identity', **kw):
    return dict(**{k: operation[k] for k in ('part_id', 'route_id', 'operation_id')},
                inputs=inputs, outputs=outputs, kind=kind, **kw)


def linear():
    a, b = op('a'), op('b', dependencies=['a'])
    return dict(operations=[a, b], states=[state('raw', external=True), state('intermediate'), state('finished')],
                operation_flows=[flow(a, ['raw'], ['intermediate'], 'transform', yield_fraction=q(.8, '1')),
                                 flow(b, ['intermediate'], ['finished'], 'transform', yield_fraction=q(.5, '1'))],
                selected_routes={'part': 'route'}, final_demands=[dict(state_id='finished', quantity=q(4))])


def plan(doc):
    return RouteStatePlanner().plan(doc)['selections'][0]


def demand(result, ident):
    return next(r for r in result['state_demands'] if r['state_id'] == ident)


def test_compound_yields_backward_and_provenance():
    source = linear()
    before = deepcopy(source)
    p = plan(source)
    assert p['status'] == 'planned'
    assert demand(p, 'raw')['quantity']['value'] == pytest.approx(10)
    assert demand(p, 'intermediate')['quantity']['value'] == 8
    assert p['topological_order'] == [key(o) for o in source['operations']]
    assert all(c['program'] == 'engineering_calculation_engine.py' for c in p['calculations'])
    assert p['external_requirements'][0]['supply_status'] == 'external_supply'
    assert source == before
    assert p['operations'][0]['boundary']['basis'] == 'inferred_structural_boundary'


def assembly():
    a, b, c = op('form', 'panel'), op('finish', 'bolt'), op('assemble', 'pack')
    return dict(operations=[a, b, c],
        bom_items=[dict(component_id='panel', parent_id='pack', per_parent_quantity=q(.5, 'kg/piece', basis='per_parent_output')),
                   dict(component_id='bolt', parent_id='pack', per_parent_quantity=q(4, 'piece/piece', basis='per_parent_output')),
                   dict(component_id='pack')],
        states=[state('panel_raw', part='panel', external=True), state('panel', part='panel'),
                state('bolts_raw', 'piece', 'bolt', True), state('bolts', 'piece', 'bolt'), state('pack', 'piece', 'pack')],
        operation_flows=[flow(a, ['panel_raw'], ['panel'], 'transform', yield_fraction=q(.8, '1')),
                         flow(b, ['bolts_raw'], ['bolts']), flow(c, ['panel', 'bolts'], ['pack'], 'assembly')],
        selected_routes={'panel': 'route', 'bolt': 'route', 'pack': 'route'},
        final_demands=[dict(state_id='pack', quantity=q(10, 'piece'))])


def test_assembly_bom_per_parent_mapping_and_units():
    p = plan(assembly())
    assert p['status'] == 'planned'
    assert demand(p, 'panel_raw')['quantity']['value'] == 6.25
    assert demand(p, 'bolts_raw')['quantity']['value'] == 40
    assert len(p['material_connections']) == 4
    assert any(a.get('basis') == 'inferred_quantity_mapping' for a in p['assumptions'])


def test_bare_bom_total_quantity_never_becomes_assembly_coefficient():
    doc = assembly()
    doc['bom_items'][1]['quantity'] = doc['bom_items'][1].pop('per_parent_quantity')
    p = plan(doc)
    assert demand(p, 'bolts_raw')['status'] == 'unknown'
    assert demand(p, 'panel_raw')['quantity']['value'] == 6.25
    assert p['status'] == 'partial'


def test_alternatives_are_independent_and_preserved():
    doc = linear()
    alternate = op('alternate', route='other')
    doc['operations'].append(alternate)
    doc['operation_flows'].append(flow(alternate, ['raw'], ['finished'], 'transform', yield_fraction=q(.5, '1')))
    doc['selections'] = [dict(selection_id=r, selected_routes={'part': r}, final_demands=doc['final_demands']) for r in ['route', 'other']]
    result = RouteStatePlanner().plan(doc)
    assert len(result['route_alternatives']) == 2
    assert [demand(p, 'raw')['quantity']['value'] for p in result['selections']] == [10, 8]


def split():
    a = op('split')
    return dict(operations=[a], states=[state('raw', external=True), state('a'), state('b')],
                operation_flows=[flow(a, ['raw'], ['a', 'b'], 'split', fractions={'a': q(.6, '1'), 'b': q(.4, '1')})],
                selected_routes={'part': 'route'}, final_demands=[dict(state_id='a', quantity=q(6)), dict(state_id='b', quantity=q(8))])


def test_split_fixed_coproduct_demand_uses_maximum_not_sum():
    p = plan(split())
    assert demand(p, 'raw')['quantity']['value'] == 20
    products = p['operation_demands'][0]['coproduct_production']
    assert products['a']['quantity']['value'] == 12
    assert products['a']['surplus']['value'] == 6
    assert products['b']['surplus']['value'] == 0


@pytest.mark.parametrize('fractions,remainder', [({'a': q(.8,'1'), 'b': q(.4,'1')}, None),
                                               ({'a': q(.3,'1'), 'b': q(.4,'1')}, None),
                                               ({'a': q(0,'1'), 'b': q(1,'1')}, None),
                                               ({'a': q(.6,'kg'), 'b': q(.4,'1')}, None)])
def test_invalid_split_is_partial(fractions, remainder):
    doc = split()
    doc['operation_flows'][0].update(fractions=fractions, remainder=remainder)
    assert demand(plan(doc), 'raw')['status'] == 'unknown'


def test_explicit_split_loss_remainder():
    doc = split()
    doc['operation_flows'][0].update(fractions={'a': q(.5,'1'), 'b': q(.25,'1')}, remainder='loss')
    assert demand(plan(doc), 'raw')['quantity']['value'] == 32


def shared():
    a, b, c = op('base'), op('branch1'), op('branch2')
    return dict(operations=[a,b,c], states=[state('raw', external=True), state('shared'), state('out1'), state('out2')],
                operation_flows=[flow(a, ['raw'], ['shared']), flow(b, ['shared'], ['out1']), flow(c, ['shared'], ['out2'])],
                selected_routes={'part':'route'}, final_demands=[dict(state_id='out1', quantity=q(3)),dict(state_id='out2',quantity=q(5))])


def test_shared_state_consumers_sum_and_partial_propagates():
    doc = shared()
    assert demand(plan(doc), 'raw')['quantity']['value'] == 8
    doc['final_demands'][1]['quantity'] = None
    p = plan(doc)
    assert demand(p, 'raw')['status'] == 'partial'
    assert demand(p, 'raw')['quantity']['value'] == 3
    assert p['status'] == 'partial'


@pytest.mark.parametrize('defect', ['cycle','dangling','duplicate_producer','unknown_state'])
def test_bad_graphs_fail(defect):
    doc = linear()
    if defect == 'cycle': doc['operations'][0]['dependencies'] = ['b']
    if defect == 'dangling': doc['operations'][1]['dependencies'] = ['absent']
    if defect == 'duplicate_producer': doc['operation_flows'][1]['outputs'] = ['intermediate']
    if defect == 'unknown_state': doc['operation_flows'][0]['inputs'] = ['absent']
    with pytest.raises(ValueError): plan(doc)


def test_material_cycle_without_execution_cycle_rejected():
    doc = linear()
    doc['operation_flows'][0]['inputs'] = ['finished']
    with pytest.raises(ValueError, match='cycle'): plan(doc)


def test_missing_yield_never_assumed_lossless():
    doc = linear()
    del doc['operation_flows'][0]['yield_fraction']
    p = plan(doc)
    assert demand(p, 'raw')['status'] == 'unknown'
    assert demand(p, 'intermediate')['quantity']['value'] == 8


def test_input_origin_must_be_explicit():
    doc = linear()
    doc['states'][0]['external_supply'] = False
    p = plan(doc)
    assert p['status'] == 'partial'
    assert p['external_requirements'][0]['supply_status'] == 'unresolved_origin'


def test_quantity_basis_and_units_not_guessed():
    doc = linear()
    doc['states'][0]['quantity_basis']['unit'] = 'piece'
    assert demand(plan(doc), 'raw')['status'] == 'unknown'
    doc['states'][0]['quantity_basis'] = {'unit': 'kg', 'basis': 'per_piece'}
    assert demand(plan(doc), 'raw')['status'] == 'unknown'


def test_compatible_units_convert():
    doc = linear()
    doc['final_demands'][0]['quantity'] = q(4000, 'g')
    assert demand(plan(doc), 'raw')['quantity']['value'] == 10


def test_execution_edges_not_silently_treated_as_material():
    doc = linear()
    doc.pop('operation_flows')
    doc['final_demands'] = []
    doc['infer_linear_flows'] = False
    p = plan(doc)
    assert len(p['execution_dependencies']) == 1
    assert not any(c['source_operation'] for c in p['material_connections'])
    doc['infer_linear_flows'] = True
    p = plan(doc)
    inferred = [c for c in p['material_connections'] if c['source_operation']]
    assert len(inferred) == 1 and inferred[0]['basis'] == 'inferred'
    assert all(o['transfer']['kind'] == 'unknown' for o in p['operations'])


def test_unique_bom_child_exit_can_propose_assembly_join():
    a, b = op('finish', 'child'), op('join', 'parent', assembly_join=True)
    p = plan(dict(operations=[a,b], selected_routes={'child':'route','parent':'route'},
                  bom_items=[dict(component_id='child',parent_id='parent'),dict(component_id='parent')]))
    join = next(o for o in p['operations'] if o['source']['part_id'] == 'parent')
    assert join['transfer']['kind'] == 'assembly'
    assert join['input_states'] == [key(a)+':output']
    assert join['transfer']['connection_basis'] == 'inferred'
    assert join['transfer']['coefficients'] == {}


def test_route_selection_is_not_automatic():
    doc = linear()
    doc['selected_routes'] = {}
    doc['final_demands'] = []
    p = plan(doc)
    assert p['status'] == 'partial' and not p['operations']
    doc['selected_routes'] = {'part':'absent'}
    with pytest.raises(ValueError, match='Unknown selected route'): plan(doc)


def test_namespaced_same_route_and_operation_ids_across_parts():
    doc = assembly()
    for o in doc['operations']: o['operation_id'] = 'same'
    for f in doc['operation_flows']: f['operation_id'] = 'same'
    assert len(plan(doc)['topological_order']) == 3


def test_range_propagation_and_zero_demand():
    doc = linear()
    doc['final_demands'][0]['quantity'] = dict(range=[4,8],unit='kg')
    assert demand(plan(doc), 'raw')['quantity']['range'] == [10,20]
    doc['final_demands'][0]['quantity'] = q(0)
    assert demand(plan(doc), 'raw')['quantity']['value'] == 0


def test_step2_envelope_and_no_mutation():
    doc = linear()
    doc['process_engineering'] = dict(operations=doc.pop('operations'), source='existing Step 2')
    result = RouteStatePlanner().plan(doc)
    assert result['source_document'] == doc
    assert len(result['source_sha256']) == 64
    assert result['consumer_contract']['intended_consumer'] == 'manufacturing_systems_engineer.py'
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('model,operands,unit', [
    ('upstream_yield',[q(1),q(0,'1')],'kg'),
    ('upstream_yield',[q(1),q(1.2,'1')],'kg'),
    ('upstream_yield',[q(1),q(1,'kg')],'kg'),
    ('identity',[q(-1)],'kg'),('identity',[q(float('inf'))],'kg'),
    ('identity',[dict(range=[2,1],unit='kg')],'kg'),
    ('sum',[q(1),q(1,'piece')],'kg'),
    ('difference',[q(1),q(2)],'kg')])
def test_step4_flow_arithmetic_rejects_bad_physics(model, operands, unit):
    with pytest.raises((ValueError,TypeError)):
        FlowQuantityCalculator().calculate(model, operands, unit)


def test_step4_range_and_unit_conversion():
    result = FlowQuantityCalculator().calculate('upstream_yield', [q(1000,'g'), dict(range=[.5,1],unit='1')], 'kg')
    assert result['quantity'] == {'range':[1,2], 'unit':'kg'}


def complex_flow():
    ops, flows = [], []
    for route, blank_share, remnant_share in (('laser', .7, .2), ('punch', .8, .1)):
        cut, bend, tab = (op(n + '_' + route, 'plate', route) for n in ('cut', 'bend', 'tab'))
        ops += [cut, bend, tab]
        flows += [flow(cut, ['sheet'], ['blank', 'remnant'], 'split', remainder='loss',
                       fractions={'blank': q(blank_share, '1'), 'remnant': q(remnant_share, '1')}),
                  flow(bend, ['blank'], ['bent'], 'transform', yield_fraction=q(.9, '1')),
                  flow(tab, ['blank'], ['tab'])]
    prep, feed, join = op('prep', 'bracket'), op('feed', 'wire'), op('join', 'frame')
    ops += [prep, feed, join]
    flows += [flow(prep, ['bracket_raw'], ['bracket']), flow(feed, ['wire_raw'], ['wire']),
              flow(join, ['bent', 'bracket', 'wire'], ['frame'], 'assembly')]
    routes = {'bracket': 'route', 'wire': 'route', 'frame': 'route'}
    demands = [dict(state_id='frame', quantity=q(10, 'piece')), dict(state_id='tab', quantity=q(2))]
    return dict(operations=ops, operation_flows=flows,
        bom_items=[dict(component_id='plate', parent_id='frame', per_parent_quantity=q(.8, 'kg/piece', basis='per_parent_output')),
                   dict(component_id='bracket', parent_id='frame', per_parent_quantity=q(.15, 'kg/piece', basis='per_parent_output')),
                   dict(component_id='wire', parent_id='frame', per_parent_quantity=q(.05, 'kg/piece', basis='per_parent_output')),
                   dict(component_id='frame')],
        states=[state('sheet', part='plate', external=True), state('blank', part='plate'), state('remnant', part='plate'),
                state('bent', part='plate'), state('tab', part='plate'),
                state('bracket_raw', part='bracket', external=True), state('bracket', part='bracket'),
                state('wire_raw', part='wire', external=True), state('wire', part='wire'), state('frame', 'piece', 'frame')],
        selections=[dict(selection_id=r, selected_routes=dict(routes, plate=r), final_demands=demands) for r in ('laser', 'punch')])


def test_complex_flow_alternatives_split_join_addition_remnant_rejection_and_shared_state():
    laser, punch = RouteStatePlanner().plan(complex_flow())['selections']
    blank = 8 / .9 + 2
    assert demand(laser, 'blank')['quantity']['value'] == pytest.approx(blank)
    assert demand(laser, 'sheet')['quantity']['value'] == pytest.approx(blank / .7)
    assert demand(punch, 'sheet')['quantity']['value'] == pytest.approx(blank / .8)
    assert demand(laser, 'wire_raw')['quantity']['value'] == pytest.approx(.5)
    assert demand(laser, 'bracket_raw')['quantity']['value'] == pytest.approx(1.5)
    cut = next(d for d in laser['operation_demands'] if d.get('coproduct_production'))
    assert cut['coproduct_production']['remnant']['quantity']['value'] == pytest.approx(blank / .7 * .2)
    assert not any(k.endswith('_punch"]') for k in laser['topological_order'])
    doc = complex_flow()
    doc['operations'].append(op('rework_laser', 'plate', 'laser'))
    doc['states'].append(state('reworked', part='plate'))
    doc['operation_flows'][1]['inputs'] = ['blank', 'reworked']
    doc['operation_flows'].append(flow(doc['operations'][-1], ['bent'], ['reworked']))
    with pytest.raises(ValueError, match='rework or loop is not supported.*bend_laser'):
        RouteStatePlanner().plan(doc)
