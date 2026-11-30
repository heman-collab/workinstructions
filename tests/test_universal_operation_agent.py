from copy import deepcopy
import json
from pathlib import Path

import pytest

from universal_operation_agent import UniversalOperationAgent, prepare
from engineering_calculation_engine import CalculationEngine, solve, validate_quantity_target
from engineering_models import REGISTRY


def example():
    return json.loads((Path(__file__).resolve().parents[1]/'examples/universal_operation.json').read_text())


def run(tmp_path, doc=None):
    return UniversalOperationAgent(tmp_path).simulate(doc or example())


def field(result, category, scenario=0):
    return result['scenarios'][scenario]['categories'][category][0]


def value(result, category):
    return field(result, category)['quantity']['value']


def test_full_contract_separates_yields_and_rejects(tmp_path):
    doc=example(); original=deepcopy(doc)
    r=run(tmp_path,doc)
    assert r['status']=='partial'  # Numerical results exist; the offline one-candidate search is incomplete.
    assert r['machine_selection']['candidate_shortfall']==4
    assert value(r,'outgoing_state')==pytest.approx(.72)
    assert value(r,'required_inputs')==1
    assert value(r,'material_retention')==pytest.approx(.8)
    assert value(r,'acceptance_yield')==pytest.approx(.9)
    assert value(r,'scrap')==.1
    assert value(r,'reusable_remnants')==.06
    assert value(r,'losses')==.04
    assert value(r,'rejected_outputs')==pytest.approx(.08)
    assert value(r,'processing_time')==60
    assert value(r,'energy')==pytest.approx(2/60)
    assert r['scenarios'][0]['material_balance_status']=='passed'
    assert field(r,'consumables')['status']=='not_applicable'
    assert r['input_snapshot']==original and doc==original
    assert r['handoff']['connection_status']=='available_via_coordinator'
    assert not r['handoff']['direct_planner_write']
    assert field(r,'outgoing_state')['provenance']['program']=='engineering_calculation_engine.py'


def test_missing_acceptance_is_unknown_not_one(tmp_path):
    doc=example();del doc['operation_context']['parameters']['acceptance_yield_mass']
    r=run(tmp_path,doc)
    assert r['status']=='partial'
    assert field(r,'acceptance_yield')['quantity'] is None
    assert field(r,'outgoing_state')['quantity'] is None
    assert value(r,'processing_time')==60
    assert 'Missing parameter: acceptance_yield_mass' in str(r)


def test_missing_remnant_is_not_zero(tmp_path):
    doc=example();del doc['operation_context']['parameters']['remnant_mass']
    assert field(run(tmp_path,doc),'reusable_remnants')['status']=='unknown'


def test_outgoing_result_does_not_copy_target_and_checks_shortfall(tmp_path):
    doc=example();doc['target_output']['parameters']['mass']['value']=.9
    r=run(tmp_path,doc)
    assert value(r,'outgoing_state')==pytest.approx(.72)
    assert r['status']=='partial'
    assert field(r,'outgoing_state')['target_validation']['status']=='not_met_or_uncertain'


def test_unknown_target_measurement_keeps_plan_partial(tmp_path):
    doc=example();doc['target_output']['parameters']['thickness']={'value':5,'unit':'mm'}
    r=run(tmp_path,doc)
    assert r['status']=='partial'
    assert 'Target parameter not validated' in str(r['scenarios'][0]['completeness'])


@pytest.mark.parametrize('category,binding',[
    ('material_retention','@material.acceptance_yield_mass'),
    ('acceptance_yield','@material.material_retention'),
    ('scrap','@material.rejected_mass'),
    ('losses','@material.scrap_mass')])
def test_semantically_wrong_or_duplicate_destinations_rejected(tmp_path,category,binding):
    doc=example()
    next(c for c in doc['result_contract'] if c['category']==category)['binding']=binding
    r=run(tmp_path,doc)
    assert r['status']=='partial'
    assert field(r,category)['quantity'] is None


def test_count_acceptance_cannot_be_labelled_mass(tmp_path):
    doc=example()
    next(c for c in doc['result_contract'] if c['category']=='acceptance_yield')['yield_basis']='count'
    assert field(run(tmp_path,doc),'acceptance_yield')['quantity'] is None


def test_invalid_negative_mass_stream_rejected(tmp_path):
    doc=example();doc['operation_context']['parameters']['scrap_mass']['value']=2
    r=run(tmp_path,doc)
    assert field(r,'outgoing_state')['status']=='unknown'
    assert 'Negative physical output' in str(r)


def test_missing_category_preserves_unknown(tmp_path):
    doc=example();doc['result_contract']=[c for c in doc['result_contract'] if c['category']!='consumables']
    r=run(tmp_path,doc)
    assert r['status']=='partial'
    assert field(r,'consumables')['quantity'] is None


def test_not_applicable_needs_explanation():
    doc=example();doc['result_contract'][-1].pop('rationale')
    with pytest.raises(ValueError,match='rationale'):prepare(doc)


def test_reserved_namespace_and_duplicate_state_ids():
    doc=example();doc['operation_context']['parameters']['incoming.feed.mass']={'value':2,'unit':'kg'}
    with pytest.raises(ValueError,match='Reserved'):prepare(doc)
    doc=example();doc['incoming_material_states']*=2
    with pytest.raises(ValueError,match='unique'):prepare(doc)


def test_target_input_cannot_be_direct_output_binding():
    doc=example();doc['result_contract'][0]['binding']='target.mass'
    with pytest.raises(ValueError,match='never copied'):prepare(doc)


def test_tool_parameter_identity_is_preserved_and_checked():
    doc=example();doc['tool_configuration']['parameters']['diameter']={'value':10,'unit':'mm'}
    op,_=prepare(doc)
    assert op['parameters']['tool.diameter']['machine']['model']=='TEST-01'
    assert op['parameters']['tool.diameter']['tool']['tool_id']=='example-tool'
    doc['tool_configuration']['parameters']['diameter']['machine']={'manufacturer':'wrong','model':'wrong','configuration':None}
    with pytest.raises(ValueError,match='different machine'):prepare(doc)


def test_wrong_machine_power_cannot_be_used(tmp_path):
    doc=example();doc['operation_context']['parameters']['operating_input_power']['machine']['model']='OTHER'
    r=run(tmp_path,doc)
    assert field(r,'energy')['quantity'] is None
    assert value(r,'outgoing_state')==pytest.approx(.72)


def test_assumptions_are_delegated_and_scenarios_not_merged(tmp_path):
    doc=example();del doc['operation_context']['parameters']['acceptance_yield_mass']
    def scenario(ident,acceptance):
        return {'id':ident,'assumptions':{'acceptance_yield_mass':{'value':acceptance,'unit':'1',
            'rationale':'Explicit sensitivity case','basis':'Caller scenario, not empirical default',
            'applicability_conditions':['Same material mass and inspection population']}}}
    doc['operation_context']['scenarios']=[scenario('lower',.8),scenario('upper',.9)]
    r=run(tmp_path,doc)
    assert len(r['scenarios'])==2
    assert field(r,'outgoing_state',0)['quantity']['value']==pytest.approx(.64)
    assert field(r,'outgoing_state',1)['quantity']['value']==pytest.approx(.72)
    assert field(r,'outgoing_state',0)['status']=='conditional_estimate'
    assert field(r,'outgoing_state',0)['provenance']['assumptions']
    assert not r['scenarios'][0]['aggregation_performed']


def test_assumption_without_basis_is_not_used(tmp_path):
    doc=example();del doc['operation_context']['parameters']['acceptance_yield_mass']
    doc['operation_context']['scenarios']=[{'id':'bad','assumptions':{'acceptance_yield_mass':{'value':1,'unit':'1'}}}]
    assert field(run(tmp_path,doc),'acceptance_yield')['quantity'] is None


def test_backward_demand_keeps_two_yields_and_unallocated_removal(tmp_path):
    doc=example();op=doc['operation_context']
    op['parameters']['material_retention']={'value':.8,'unit':'1'}
    op['calculation_requests']=[{'id':'demand','model':'operation_backward_mass_demand',
        'bindings':{'accepted_mass':'target.mass'},'rationale':'Backward demand','condition_assumptions':{}}]
    doc['result_contract']=[{'id':'feed','category':'required_inputs','meaning':'Total feed including additions',
        'binding':'@demand.required_material_mass','unit':'kg','quantity_basis':'same run'}]
    r=run(tmp_path,doc)
    assert value(r,'required_inputs')==pytest.approx(1)
    assert field(r,'scrap')['quantity'] is None
    assert r['status']=='partial'


def test_ledger_rejects_inconsistent_closure(tmp_path):
    doc=example();op=doc['operation_context']
    op['parameters'].update(accepted_mass={'value':.9,'unit':'kg'},rejected_mass={'value':.1,'unit':'kg'})
    op['conditions']['rejected_mass_not_already_in_scrap']=True
    op['calculation_requests'][0]['model']='operation_material_ledger'
    r=run(tmp_path,doc)
    assert field(r,'outgoing_state')['quantity'] is None
    assert r['scenarios'][0]['material_balance_status']=='failed_or_uncertain'


def test_count_model_and_zero_acceptance():
    m=REGISTRY['acceptance_count_balance']
    r,_=solve(m,{'processed_count':{'value':10,'unit':'piece'},'accepted_count':{'value':0,'unit':'piece'}})
    assert r['acceptance_yield_count']['value']==0
    with pytest.raises(ValueError):solve(m,{'processed_count':{'value':10,'unit':'piece'},'accepted_count':{'value':11,'unit':'piece'}})


def test_target_units_and_intervals():
    assert validate_quantity_target({'value':720,'unit':'g'},{'value':.72,'unit':'kg'},'kg')['status']=='supported'
    assert validate_quantity_target({'range':[.7,.8],'unit':'kg'},{'value':.72,'unit':'kg'},'kg')['status']=='not_met_or_uncertain'
    with pytest.raises(ValueError):validate_quantity_target({'value':1,'unit':'kg'},{'value':1,'unit':'piece'},'kg')


def test_fallback_results_stay_provisional_and_delegate_to_step4(tmp_path):
    class QwenFixture:
        identity={'model':'test fixture, no live model'}
        def __init__(self): self.calls=[]
        def structured(self,*args):
            self.calls.append(args)
            return {'name':'pressure_volume_work','description':'Constant differential pressure work',
                'inputs':[{'symbol':'p','parameter':'pressure','unit':'Pa','meaning':'Differential pressure','scope':'operation','nonnegative':True},
                          {'symbol':'v','parameter':'volume','unit':'m**3','meaning':'Displaced volume','scope':'operation','nonnegative':True}],
                'equations':[{'output':'useful_work','unit':'J','expression':'p * v','basis':'W = pressure times displaced volume','nonnegative':True}],
                'conditions':[{'id':'constant_pressure','statement':'Constant differential pressure','rationale':'Constant boundary work assumption'}],
                'limitations':['Useful work only, no pump losses'],
                'sanity_cases':[{'inputs':{'p':100,'v':2},'expected':{'useful_work':200}}]}
    doc={'operation_context':{'operation_id':'one','part_id':'part','route_id':'r','name':'Pressure displacement',
          'parameters':{'pressure':{'value':100,'unit':'kPa'},'volume':{'value':10,'unit':'liter'}},
          'conditions':{},'calculation_requests':[{'id':'missing','model':'new_unknown_model','bindings':{}}],
          'desired_outputs':{'useful_work':{'unit':'J','meaning':'Useful mechanical boundary work'}}},
         'incoming_material_states':[],'target_output':{},
         'result_contract':[{'id':'work','category':'energy','unit':'J','meaning':'Useful mechanical work, not electrical input',
                             'quantity_basis':'single stroke','binding':'@provisional_fallback.useful_work'}]}
    model=QwenFixture()
    engine=CalculationEngine(tmp_path/'step4',generation_model=model,max_generation_attempts=1,provisional_store=tmp_path/'cache')
    r=UniversalOperationAgent(tmp_path,engine=engine).simulate(doc)
    assert len(model.calls)==1
    assert value(r,'energy')==pytest.approx(1000)
    assert field(r,'energy')['status']=='provisional_estimate'
    assert r['scenarios'][0]['completeness']['provisional_outputs']
    assert r['status']=='partial'  # useful work alone is not a complete operation material/resource contract
