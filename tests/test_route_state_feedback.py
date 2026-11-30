"""Scenario-local, demand-specific operator feedback; no live model or network."""
from copy import deepcopy

import pytest

from route_state_planner import RouteStatePlanner, key


def q(value, unit='kg'):
    return dict(value=value, unit=unit)


def document():
    operation = dict(part_id='part', route_id='route', operation_id='form', name='Form material',
                     dependencies=[], requirements={})
    return dict(operations=[operation], selected_routes={'part': 'route'},
        states=[dict(state_id=s, part_id='part', external_supply=s != 'finished',
                     quantity_basis=dict(unit='kg', basis='total_for_selection'))
                for s in ('feed', 'addition', 'finished')],
        operation_flows=[dict(**operation, inputs=['feed', 'addition'], outputs=['finished'],
                             kind='transform', yield_fraction=q(.9, '1'))],
        final_demands=[dict(state_id='finished', quantity=q(9))])


def feedback():
    return dict(selection_id='selected', quantity_basis='total_for_selection',
                output_demands={'finished': q(9000, 'g')},
                required_inputs={'feed': q(10), 'addition': q(2)},
                provenance=dict(program='universal_operation_agent.py', scenario_id='base'),
                material_retention=[dict(quantity=q(.8, '1'))],
                acceptance_yield=[dict(quantity=q(.9, '1'), yield_basis='mass')],
                machine_constraints=['Configuration suitability unresolved'])


def updated(doc=None, result=None):
    doc = document() if doc is None else doc
    return RouteStatePlanner().apply_feedback(doc, 'selected', key(doc['operations'][0]),
                                             feedback() if result is None else result)


def selection(doc):
    return RouteStatePlanner().plan(doc)['selections'][0]


def state_demand(plan, state):
    return next(d for d in plan['state_demands'] if d['state_id'] == state)


def test_multi_input_feedback_is_absolute_and_keeps_dispositions_and_units():
    doc, f = document(), feedback()
    before_doc, before_feedback = deepcopy(doc), deepcopy(f)
    changed = updated(doc, f)
    p = selection(changed)
    assert p['status'] == 'planned'
    assert state_demand(p, 'feed')['quantity']['value'] == 10
    assert state_demand(p, 'addition')['quantity']['value'] == 2
    applied = p['operation_demands'][0]['operator_feedback']
    assert applied['status'] == 'applied'
    assert applied['source']['material_retention'] == f['material_retention']
    assert applied['source']['acceptance_yield'] == f['acceptance_yield']
    assert applied['source']['machine_constraints'] == f['machine_constraints']
    assert applied['demand_validation']['finished']['program'] == 'engineering_calculation_engine.py'
    assert doc == before_doc and f == before_feedback
    assert changed['selections'][0]['operation_flows'][0]['operator_feedback']['selected'] == f


def test_stale_feedback_cannot_fall_back_to_old_yield():
    doc = document()
    doc['operation_flows'][0]['inputs'] = ['feed']
    f = feedback()
    f['required_inputs'].pop('addition')
    changed = updated(doc, f)
    changed['selections'][0]['final_demands'][0]['quantity'] = q(18)
    p = selection(changed)
    assert p['status'] == 'partial'
    assert state_demand(p, 'feed')['quantity'] is None
    assert 'stale' in str(p['unresolved'])


@pytest.mark.parametrize('defect', ['selection', 'input_ports', 'output_ports', 'provenance', 'basis', 'negative'])
def test_invalid_feedback_is_partial_and_inputs_are_unknown(defect):
    f = feedback()
    if defect == 'selection': f['selection_id'] = 'other'
    if defect == 'input_ports': f['required_inputs'].pop('addition')
    if defect == 'output_ports': f['output_demands']['absent'] = q(1)
    if defect == 'provenance': f['provenance'] = {}
    if defect == 'basis': f['quantity_basis'] = 'per_piece'
    if defect == 'negative': f['required_inputs']['addition'] = q(-2)
    p = selection(updated(result=f))
    assert p['status'] == 'partial'
    assert state_demand(p, 'feed')['quantity'] is None
    assert state_demand(p, 'addition')['quantity'] is None
    assert any(i['reason'] == 'operator_feedback_rejected' for i in p['unresolved'])


@pytest.mark.parametrize('place', ['feedback_input', 'feedback_output', 'demand'])
def test_intervals_require_explicit_resolution(place):
    doc, f = document(), feedback()
    if place == 'feedback_input': f['required_inputs']['feed'] = dict(range=[10, 12], unit='kg')
    if place == 'feedback_output': f['output_demands']['finished'] = dict(range=[9, 9], unit='kg')
    if place == 'demand': doc['final_demands'][0]['quantity'] = dict(range=[9, 10], unit='kg')
    p = selection(updated(doc, f))
    assert p['status'] == 'partial'
    assert state_demand(p, 'feed')['quantity'] is None


def test_feedback_scope_preserves_other_selections_and_prior_source():
    doc = document()
    doc['operation_flows'][0]['inputs'] = ['feed']
    doc['selections'] = [dict(selection_id=s, selected_routes=doc['selected_routes'], final_demands=doc['final_demands'])
                         for s in ['selected', 'other']]
    f = feedback()
    f['required_inputs'] = {'feed': q(12)}
    before = deepcopy(doc)
    changed = updated(doc, f)
    p, other = RouteStatePlanner().plan(changed)['selections']
    assert state_demand(p, 'feed')['quantity']['value'] == 12
    assert state_demand(other, 'feed')['quantity']['value'] == 10
    assert changed['selections'][1] == before['selections'][1]
    assert doc == before


def test_unrequired_coproduct_accepts_explicit_none():
    doc = document()
    doc['states'].append(dict(state_id='coproduct', part_id='part', external_supply=False,
                             quantity_basis=dict(unit='kg', basis='total_for_selection')))
    doc['operation_flows'][0].update(inputs=['feed'], outputs=['finished', 'coproduct'], kind='split')
    f = feedback()
    f['output_demands']['coproduct'] = None
    f['required_inputs'] = {'feed': q(12)}
    p = selection(updated(doc, f))
    assert p['status'] == 'planned'
    assert state_demand(p, 'feed')['quantity']['value'] == 12
    assert state_demand(p, 'coproduct')['status'] == 'not_required'


def test_installs_inferred_ports_without_changing_the_original():
    doc = document()
    doc.pop('operation_flows')
    doc['states'] = []
    op_key = key(doc['operations'][0])
    input_id, output_id = op_key + ':input', op_key + ':output'
    doc['operations'][0]['requirements']['quantity'] = q(9)
    doc['final_demands'][0]['state_id'] = output_id
    f = feedback()
    f['output_demands'] = {output_id: q(9)}
    f['required_inputs'] = {input_id: q(12)}
    changed = updated(doc, f)
    p = selection(changed)
    assert state_demand(p, input_id)['quantity']['value'] == 12
    assert 'operation_flows' not in doc
    assert p['status'] == 'partial'  # inferred raw supply origin still unknown


def test_unknown_operation_or_selection_cannot_be_updated():
    doc = document()
    with pytest.raises(ValueError, match='selection'):
        RouteStatePlanner().apply_feedback(doc, 'absent', key(doc['operations'][0]), feedback())
    with pytest.raises(ValueError, match='operation'):
        RouteStatePlanner().apply_feedback(doc, 'selected', 'absent', feedback())
