"""Synthetic candidate/configuration fixtures; no network or model loading."""
from copy import deepcopy
import pytest
from engineering_calculation_engine import CalculationEngine
from engineering_evidence import identity, compatibility
from test_engineering_calculation import operation, req, obs, outcome


def candidates(n=5):
    return [dict(manufacturer='Synthetic only',model='TEST-'+str(i),configuration='setup-A',rank=i) for i in range(n)]


class Evidence:
    def __init__(self,values):self.values=values;self.calls=[]
    def parameters(self,machine):
        self.calls.append(identity(machine))
        return {k:dict(v,origin='sourced',machine=identity(machine),evidence={'url':'https://fixture.invalid/'+machine['model'],
                'quote':'Synthetic test observation'}) for k,v in self.values.get(machine['model'],{}).items()},[],[]


def engine(tmp,values,**kw):return CalculationEngine(tmp,evidence=Evidence(values),max_generation_attempts=0,**kw)


def power_op(pool):
    op=operation({'duration':obs(1,'h')},[req('operating_power_energy')],pool[0])
    op['candidate_machines']=pool  # Includes original again; must not consume two slots.
    return op


def test_fifth_has_evidence_and_overrides_assumption(tmp_path):
    pool=candidates(6);op=power_op(pool)
    op['scenarios']=[dict(id='s',assumptions={'operating_input_power':dict(value=99,unit='kW',machine=identity(pool[4]),
        rationale='Synthetic hypothesis',basis='Sensitivity only',applicability_conditions=['Fixture'])})]
    e=engine(tmp_path,{'TEST-4':{'operating_input_power':obs(7,'kW')}})
    r=e.run({'operations':[op]})['operations'][0];s=r['machine_selection']
    assert s['selected']==identity(pool[4]) and s['replacement']
    assert s['eligible_candidates_evaluated']==5 and s['candidate_shortfall']==0
    assert len(s['evaluated_candidates'])==5
    assert outcome(r)['outputs']['input_energy']['value']==7
    assert not outcome(r)['assumptions']
    assert outcome(r)['parameters']['operating_input_power']['evidence']['url'].endswith('TEST-4')


def test_complete_initial_still_evaluates_five(tmp_path):
    pool=candidates();e=engine(tmp_path,{'TEST-0':{'operating_input_power':obs(3,'kW')}})
    r=e.run({'operations':[power_op(pool)]})['operations'][0]
    assert r['machine_selection']['selected']==identity(pool[0])
    assert len(r['machine_selection']['evaluated_candidates'])==5


def test_rank_and_contradiction_replenish_pool(tmp_path):
    pool=candidates(6);pool[0]['applicability']='unsuitable'
    op=power_op([pool[0]]+list(reversed(pool[1:])))
    e=engine(tmp_path,{m['model']:{'operating_input_power':obs(2,'kW')} for m in pool})
    r=e.run({'operations':[op]})['operations'][0]
    assert r['machine_selection']['selected']==identity(pool[1])
    assert len(r['machine_selection']['evaluated_candidates'])==6
    assert r['machine_selection']['eligible_candidates_evaluated']==5


def test_config_bound_values_do_not_follow_replacement(tmp_path):
    pool=candidates();pool[0]['applicability']='unsuitable'
    pool[4]['model']=pool[0]['model'];pool[4]['configuration']='setup-B'
    op=power_op(pool);op['parameters']['operating_input_power']=obs(99,'kW',machine=identity(pool[0]))
    e=engine(tmp_path,{'TEST-0':{'operating_input_power':obs(4,'kW')}})
    r=e.run({'operations':[op]})['operations'][0]
    assert r['machine_selection']['selected']['configuration']=='setup-B'
    assert outcome(r)['outputs']['input_energy']['value']==4


def test_provided_valid_value_wins_invalid_falls_back_to_source(tmp_path):
    pool=candidates();op=power_op(pool)
    op['parameters']['operating_input_power']=obs(8,'kW',machine=identity(pool[0]))
    e=engine(tmp_path,{'TEST-0':{'operating_input_power':obs(4,'kW')}})
    assert outcome(e.run({'operations':[op]})['operations'][0])['outputs']['input_energy']['value']==8
    op['parameters']['operating_input_power']['unit']='kg'
    assert outcome(e.run({'operations':[op]})['operations'][0])['outputs']['input_energy']['value']==4


@pytest.mark.parametrize('field',['material','capability','tooling'])
def test_exact_requirement_compatibility_rechecked(field):
    m=candidates()[0];op=power_op([m]);op['requirements']['material']='Copper'
    op['tool_configuration']={'tool_id':'TOOL-A'}
    required={'material':'Copper','capability':['Manufacture item'],'tooling':{'tool_id':'TOOL-A'}}[field]
    m['compatibility_evidence']=[dict(requirement=field,required=required,machine=identity(m),status='contradicted',
        rationale='Fixture incompatible',applicability_conditions=['Fixture setup'],evidence={'source_pointer':'/test/constraint'})]
    assert any(v['status']=='contradicted' for v in compatibility(op,m,{}))
    m['configuration']='setup-B'
    assert not any(v['status']=='contradicted' for v in compatibility(op,m,{}))


def test_bounded_discovery_fills_pool_caches_and_no_early_assumptions(tmp_path):
    pool=candidates()
    class Search:
        calls=0
        def family(self,op,family):
            self.calls+=1
            assert family['candidate_limit']==4
            return {'candidates':pool[1:]}
    search=Search();e=engine(tmp_path,{'TEST-4':{'operating_input_power':obs(3,'kW')}},discovery=search)
    op=power_op(pool[:1])
    for _ in range(2):
        r=e.run({'operations':[op]})['operations'][0]
        assert r['machine_selection']['selected']==identity(pool[4])
        assert r['assumption_resolution']['status']=='not_needed'
    assert search.calls==1


def test_shortfall_and_remaining_assumptions_explicit(tmp_path):
    pool=candidates(1);op=power_op(pool)
    op['scenarios']=[dict(id='s',assumptions={'operating_input_power':dict(value=2,unit='kW',machine=identity(pool[0]),
        rationale='Unsupported test case',basis='Sensitivity only',applicability_conditions=['Fixture'])})]
    r=engine(tmp_path,{}).run({'operations':[op]})['operations'][0]
    assert r['machine_selection']['candidate_shortfall']==4
    assert r['machine_selection']['evaluation_status']=='bounded_search_exhausted'
    assert outcome(r)['status']=='conditional_estimate'
    assert outcome(r)['assumptions'][0]['rationale']=='Unsupported test case'


def test_contextual_path_resolves_fifth_before_model_call(tmp_path):
    from test_contextual_scenarios import fixture, POLICY, Model
    d=fixture();pool=candidates()
    class CheckModel(Model):
        def structured(self,payload,*args):
            assert payload['machine']==identity(pool[4])
            assert payload['known_parameters']['operating_input_power']['value']==7
            return super().structured(payload,*args)
    e=engine(tmp_path,{'TEST-4':{'operating_input_power':obs(7,'kW'),'mass_rate':obs(.1,'kg/s')}},model=CheckModel())
    out,r=e.contextual_scenario(d['planner_input']['process_engineering']['operations'][0],d['operation_contracts'][0],pool,POLICY)
    assert r['status']=='hypothetical_scenario_ready',r
    assert r['candidate_evaluation']['eligible_candidates_evaluated']==5
    assert 'operating_input_power' not in out['request']['operation_context']['scenarios'][0]['assumptions']


def test_provisional_input_contract_informs_candidate_sufficiency(tmp_path):
    pool=candidates();op=power_op(pool)
    op['calculation_requests']=[]
    op['required_parameter_specs']=[dict(parameter='tool_force',scope='machine',unit='N',nonnegative=True)]
    e=engine(tmp_path,{'TEST-4':{'tool_force':obs(42,'N')}})
    chosen,params,report=e.select_machine(op,[],pool[0],{})
    assert chosen==pool[4] and report['calculation_data_sufficient']


def test_real_flowline_feedback_uses_reselected_configuration(tmp_path):
    from test_manufacturing_systems_engineer import fixture, demand, energy_in_kwh
    from manufacturing_systems_engineer import ManufacturingSystemsEngineer
    from universal_operation_agent import UniversalOperationAgent
    doc=fixture();pool=candidates()
    for spec in doc['operation_contracts']:
        spec['request']['machine_configuration']=deepcopy(pool[0])
        params=spec['request']['operation_context']['parameters']
        params.pop('mass_rate');params.pop('operating_input_power')
        spec['request']['operation_context']['candidate_machines']=deepcopy(pool)
    e=engine(tmp_path/'step4',{'TEST-4':{'operating_input_power':obs(6,'kW'),'mass_rate':obs(.02,'kg/s')}})
    s=ManufacturingSystemsEngineer(tmp_path/'flow',operator=UniversalOperationAgent(tmp_path/'operator',engine=e)).run(doc)['scenarios'][0]
    assert s['converged']
    assert demand(s)['quantity']['value']==pytest.approx(1/.72)
    assert s['final_output'][0]['delivered']['value']==pytest.approx(.72)
    assert energy_in_kwh(s)==pytest.approx(((1/.72)+1)/.02*6/3600)
    for execution in s['operations'].values():
        assert execution['selected_scenario']['material_balance_status']=='passed'
        assert execution['result']['machine_selection']['selected']==identity(pool[4])
        assert execution['result']['machine_selection']['eligible_candidates_evaluated']==5


# --- Finding 1 regressions: five-candidate policy -------------------------------

def test_f1_cached_replay_is_not_counted_as_a_search_round(tmp_path):
    class Search:
        calls=0
        def family(self,op,family):
            self.calls+=1
            return {'candidates':[],'attempts':[{'status':'no_results'}]}
    search=Search()
    service=engine(tmp_path,{},discovery=search,max_reselections=2)
    audit=service.run({'operations':[power_op(candidates(1))]})['operations'][0]['machine_selection']
    assert audit['discovery_exhaustion']['rounds_used']==search.calls==1
    assert audit['discovery_exhaustion']['reason']=='bounded_discovery_budget_exhausted'
    assert audit['candidate_shortfall']==4


def test_f1_productive_searches_advance_to_five_candidates(tmp_path):
    pool=candidates(8)
    class Paged:
        calls=0
        def family(self,op,family):
            self.calls+=1
            excluded={v['model'] for v in family['excluded_model_identities']}
            return {'candidates':[c for c in pool if c['model'] not in excluded][:1]}
    search=Paged()
    service=engine(tmp_path,{},discovery=search,max_reselections=3)
    audit=service.run({'operations':[power_op(pool[:1])]})['operations'][0]['machine_selection']
    assert audit['eligible_candidates_evaluated']==5 and audit['evaluation_status']=='five_evaluated'
    assert search.calls==4 and 'discovery_exhaustion' not in audit


def test_f1_unproductive_searches_stop_at_round_limit(tmp_path):
    seen=[]
    class Duplicates:
        def family(self,op,family):
            # Only already-evaluated machines come back: nothing new to evaluate.
            seen.append(family['excluded_model_identities'])
            return {'candidates':candidates(1)}
    service=engine(tmp_path,{},discovery=Duplicates(),max_reselections=2)
    op=power_op(candidates(1))
    op['equipment_families']=[dict(op['equipment_families'][0],name='Family A'),dict(op['equipment_families'][0],name='Family B')]
    audit=service.run({'operations':[op]})['operations'][0]['machine_selection']
    exhaustion=audit['discovery_exhaustion']
    assert len(seen)==exhaustion['rounds_used']==exhaustion['unproductive_rounds']==2
    assert audit['eligible_candidates_evaluated']==1


# --- Finding 4 regressions: four suitability classes ---------------------------

def fit_checks(operation,machine,parameters):return compatibility(operation,machine,parameters)


def fit_class(checks):
    from engineering_evidence import suitability
    return suitability(checks)


def plate_op(**requirements):
    return {'requirements':{'material':'Aluminum alloy','material_specification':'6061-T6',**requirements},
            'equipment_families':[{'name':'laser cutting equipment','required_capability':'Fibre laser cutting'}]}


def laser(model='LX-30',**evidence):
    return {'manufacturer':'Synthetic only','model':model,'configuration':None,
            'evidence':[{'url':'https://fixture.invalid/'+model,'model_quote':model+' fibre laser',**evidence}] if evidence else []}


def test_f4_no_supporting_evidence_is_insufficient_not_compatible():
    result=fit_class(fit_checks(plate_op(),laser(),{}))
    assert result['status']=='insufficient_evidence' and not result['supported'] and not result['indicated']


def test_f4_source_mentions_make_a_machine_conditional_never_supported():
    machine=laser(capability_quote='The LX-30 cuts aluminium sheet up to 8 mm.')
    checks=fit_checks(plate_op(),machine,{})
    material=[c for c in checks if c['requirement']=='material'][0]
    assert material['status']=='indicated' and 'aluminium' in material['evidence'][0]['quote']  # aluminum/aluminium alias
    result=fit_class(checks)
    assert result['status']=='conditional' and set(result['indicated'])=={'material','capability'}
    assert 'tooling' in result['unresolved']  # unknown tooling stays unknown


def test_f4_model_scoped_negative_statement_is_incompatible():
    machine=laser(capability_quote='The LX-30 is not suitable for aluminium.')
    assert fit_class(fit_checks(plate_op(),machine,{}))['status']=='incompatible'


def test_f4_thickness_limit_must_state_the_requested_material():
    thickness={'dimensions':{'thickness':{'value':4.064,'unit':'mm'}}}
    steel=obs(3,'mm',evidence={'quote':'LX-30 maximum thickness mild steel 3 mm'})
    check=[c for c in fit_checks(plate_op(**thickness),laser(),{'max_thickness':steel}) if c['requirement']=='thickness'][0]
    assert check['status']=='unresolved' and 'material dependent' in check['reason']
    alu=obs(3,'mm',evidence={'quote':'LX-30 maximum thickness aluminium 3 mm'})
    check=[c for c in fit_checks(plate_op(**thickness),laser(),{'max_thickness':alu}) if c['requirement']=='thickness'][0]
    assert check['status']=='contradicted'  # 4.064 mm part, 3 mm aluminium limit


def test_f4_exact_assessments_for_every_requirement_are_supported():
    op=plate_op(material='Aluminum alloy');op['requirements'].pop('material_specification')
    machine=laser()
    def assessed(requirement,required):
        return {'requirement':requirement,'required':required,'machine':identity(machine),'status':'supported',
                'evidence':{'url':'https://fixture.invalid/review'},'rationale':'Engineering review','applicability_conditions':['As reviewed']}
    machine['compatibility_evidence']=[assessed('material','Aluminum alloy'),assessed('capability',['Fibre laser cutting'])]
    op['tool_configuration']=None
    checks=[c for c in fit_checks(op,machine,{}) if c['requirement'] not in ('tooling','configuration')]
    assert fit_class(checks)['status']=='supported'


def test_f4_selection_prefers_better_suitability_evidence_and_reports_counts(tmp_path):
    pool=candidates(3)
    pool[2]['evidence']=[{'url':'https://fixture.invalid/x','capability_quote':'Manufacture item with this cell.'}]
    result=engine(tmp_path,{}).run({'operations':[power_op(pool)]})['operations'][0]['machine_selection']
    assert result['selected']==identity(pool[2]) and result['suitability']['status']=='conditional'
    assert result['eligible_by_suitability']=={'supported':0,'conditional':1,'insufficient_evidence':2}


def test_f4_machine_described_for_another_material_class_is_incompatible():
    deburr={'requirements':{'material':'Aluminum alloy'},'equipment_families':[{'name':'deburring equipment'}]}
    plastic=laser('PDM630',capability_quote='the 630mm plastic deburring machine delivers uniform edge rounding')
    assert fit_class(fit_checks(deburr,plastic,{}))['status']=='conditional'
    only=laser('PDM631',capability_quote='the 631mm deburring machine is for plastic parts only')
    assert fit_class(fit_checks(deburr,only,{}))['status']=='incompatible'
    steel=laser('SDM630',capability_quote='630mm steel deburring machine for heavy steel plate')
    material=[c for c in fit_checks(deburr,steel,{}) if c['requirement']=='material'][0]
    assert material['status']=='unresolved'  # steel and aluminium are both metals: nothing concluded
    assert fit_class(fit_checks(deburr,steel,{}))['status']=='conditional'


def test_f4_end_results_show_each_machine_suitability(tmp_path):
    # conditional is fine, but it has to show in the end results
    from manufacturing_systems_engineer import machine_suitability_summary,suitability_line
    laser={'selected':{'manufacturer':'KOIKE','model':'LASERTEX-XX20Z'},'suitability':{'status':'conditional'},
           'unresolved_compatibility_checks':[{'requirement':'thickness'},{'requirement':'material'}]}
    run={'operations':{'cut':{'result':{'name':'laser cutting','machine_selection':laser}},
        'deburr':{'result':{'name':'deburr','machine_selection':{'selected':{'manufacturer':'Hypothetical equipment (no OEM claim)','model':'x'}}}},
        'drill':{'result':{'name':'drill','machine_selection':{}}}}}
    summary=machine_suitability_summary(run)
    assert [(o['operation'],o['suitability']) for o in summary['operations']]==[
        ('laser cutting','conditional'),('deburr','insufficient_evidence'),('drill','no_machine')]
    assert summary['overall']=='no_machine'  # weakest one wins
    # a step that needs no machine is shown but doesn't drag the overall label down
    run['operations']['drill']['result']['machine_selection']={'evaluation_status':'machine_not_required'}
    summary=machine_suitability_summary(run)
    assert summary['operations'][2]['suitability']=='not_required' and summary['overall']=='insufficient_evidence'
    assert suitability_line('laser cutting',laser).endswith('laser cutting: machine suitability conditional (KOIKE LASERTEX-XX20Z; open: thickness, material)')
    # ties keep discovery order and say so
    pool=candidates()
    e=engine(tmp_path,{m['model']:{'operating_input_power':obs(2,'kW')} for m in pool})
    s=e.run({'operations':[power_op(pool)]})['operations'][0]['machine_selection']
    assert s['selected']==identity(pool[0]) and '5 candidates tied, discovery order kept' in s['reason']


# --- Finding 12 regressions: machine data from linked documents ----------------

def test_f12_large_document_narrowed_to_model_instead_of_failing():
    import engineering_evidence as evidence_module
    filler='\n'.join('Unrelated catalogue line %d about other products.'%i for i in range(9000))
    text=filler+'\nLX-30 electrical power consumption: 18 kW\n'+filler
    narrowed,pages,note=evidence_module.focus_on_model(text,None,'LX-30')
    assert len(text)>evidence_module.ATTRIBUTION_TEXT_LIMIT and 'LX-30 electrical power consumption' in narrowed
    assert len(narrowed)<evidence_module.ATTRIBUTION_TEXT_LIMIT and 'narrowed' in note
    assert evidence_module.focus_on_model(filler*3,None,'LX-30')[0] is None


def test_f12_linked_datasheet_supplies_electrical_input_and_laser_power_is_not_used(tmp_path,monkeypatch):
    import engineering_evidence as evidence_module
    pages={'https://oem.example/lx30':'LX-30 fibre laser cutting machine. LX-30 laser power: 6 kW',
           'https://oem.example/docs/LX-30-datasheet.pdf':'LX-30 power consumption: 18 kW'}
    fetched=[]
    def fetch(url,**kwargs):
        fetched.append(url);return {'text':pages[url],'final_url':url,'sha256':'fixture','evidence':{}}
    monkeypatch.setattr(evidence_module,'fetch_brochure_text',fetch)
    machine={'manufacturer':'Synthetic only','model':'LX-30','configuration':None,
             'evidence':[{'url':'https://oem.example/lx30','linked_documents':['https://oem.example/docs/LX-30-datasheet.pdf']}]}
    values,gaps,_=evidence_module.MachineEvidence(tmp_path,allow_network=True).parameters(machine)
    assert fetched==list(pages)
    assert values['rated_input_power']['value']==18 and values['rated_input_power']['evidence']['document_role']=='linked_technical_document'
    assert any(g.startswith('optical_output 6') and 'not used as electrical input' in g for g in gaps)


def test_f12_technical_documents_prefer_model_named_files():
    from manufacturing_engineer import technical_documents
    urls=['https://oem.example/terms.pdf','https://oem.example/brochure-2024.pdf','https://oem.example/files/LX_30_spec.pdf']
    assert technical_documents(urls,'LX-30')==['https://oem.example/files/LX_30_spec.pdf','https://oem.example/brochure-2024.pdf']


# --- Finding 12 regressions: energy boundaries ----------------------------------

def test_f12_energy_result_states_its_boundary(tmp_path):
    service=engine(tmp_path,{'TEST-0':{'operating_input_power':obs(7,'kW')}})
    result=service.run({'operations':[power_op(candidates(1))]})['operations'][0]
    boundary=outcome(result)['energy_boundary']
    assert boundary['class']=='whole_machine_input' and 'duration' in boundary['quantity_basis']
    assert boundary['input_origin']['origin']=='sourced'
    assert any('auxiliaries' in v for v in boundary['not_modelled']) and any('idle' in v for v in boundary['not_modelled'])


def test_f12_source_stating_included_loads_is_carried_into_the_boundary():
    from engineering_models import energy_boundary
    total={'value':18,'unit':'kW','origin':'sourced','evidence':{'quote':'LX-30 total power consumption including chiller: 18 kW'}}
    boundary=energy_boundary('operating_power_energy',{'operating_input_power':total})
    assert 'including chiller' in boundary['source_states_inclusions']
    assert not any('auxiliaries' in v for v in boundary['not_modelled'])
    assert energy_boundary('work_input_energy',{})['class']=='useful_energy_conversion'
    assert energy_boundary('plate_geometry',{}) is None


def test_f12_useful_work_is_not_added_to_whole_machine_input():
    from universal_operation_agent import withhold_double_counted_energy
    def record(cls,kwh):return {'status':'calculated','quantity':{'value':kwh,'unit':'kWh'},'provenance':{'energy_boundary':{'class':cls}}}
    records=[record('whole_machine_input',0.6),record('useful_energy_conversion',0.2)]
    gaps=withhold_double_counted_energy(records)
    assert records[0]['quantity']['value']==0.6 and records[1]['quantity'] is None and 'double count' in gaps[0]
    assert withhold_double_counted_energy([record('whole_machine_input',0.6),record('specific_energy',0.1)])==[]


# --- Finding 12 regressions: power from spec tables and nameplate ratings -------

def attribute_specifications(**kw):
    from app.services.specification_attribution import attribute_specifications as attribute
    return attribute(**kw)


from engineering_evidence import MachineEvidence

F12_LATHE_TABLE=[['Specification','QK1313','QK1327','QK1330'],
             ['Capacity'],
             ['Max. length of workpiece','1500mm','1500mm','1500mm'],
             ['Spindle speed range','(L):0-130r/min','(L):20-100r/min','(L):20-100r/min'],
             ['(H):130-800r/min','(H):100-300r/min','(H):100-300r/min'],
             ['Power of spindle motor','11kw','15KW','15 Kw']]


def f12_specs(result):return {(s['role'],s['measurement']['value']) for s in result['specifications']}


def f12_page(rows,text=''):return [{'page':1,'text':text,'tables':[{'rows':rows}]}]


def test_f12_spec_table_with_section_rows_merged_cells_and_lowercase_kw():
    r=attribute_specifications(selected_model='QK1327',pages=f12_page(F12_LATHE_TABLE),source={'url':'https://oem.example/lathes'})
    assert ('main_drive_rating',15.0) in f12_specs(r)
    assert any('merged cells skipped' in u['reason'] for u in r['unresolved'])


def test_f12_single_model_page_table_needs_the_model_in_the_title_and_no_other_model():
    rows=[['Parameter','Value'],['Spindle Motor Power','30 kW (40 hp)'],['Max Spindle Speed','2,200 RPM']]
    r=attribute_specifications(selected_model='M-5',pages=f12_page(rows,'Mazak Turning Center M-5 Specs'),source={'url':'u'})
    assert ('main_drive_rating',30.0) in f12_specs(r)
    assert not attribute_specifications(selected_model='M-5',pages=f12_page(rows,'Turning centers'),source={'url':'u'})['specifications']
    other=rows+[['Compare with','QT-200']]
    assert not attribute_specifications(selected_model='M-5',pages=f12_page(other,'Mazak M-5 Specs'),source={'url':'u'})['specifications']


def test_f12_a_restated_unit_is_one_value_but_a_different_value_is_not():
    rows=[['Model','Total power'],['TX-30','30 kW (40 hp)'],['TX-40','30 kW (60 hp)']]
    assert ('installed_power',30.0) in f12_specs(attribute_specifications(selected_model='TX-30',pages=f12_page(rows),source={'url':'u'}))
    assert not attribute_specifications(selected_model='TX-40',pages=f12_page(rows),source={'url':'u'})['specifications']


def test_f12_text_table_rows_under_a_type_header_read_the_selected_column():
    text='\n'.join(['TYPE ST63W ST100W ST130W','Total power 21.54kw 23.74kw 27.52kw','MAX THICKNESS 100mm 100mm 53.92kw'])
    r=attribute_specifications(selected_model='ST100W',text=text,source={'url':'u'})
    assert f12_specs(r)=={('installed_power',23.74)}
    assert any('mixes units' in u['reason'] for u in r['unresolved'])


def test_f12_plain_power_label_stays_unresolved():
    # plain 'Power' could be laser output or input, so don't guess
    r=attribute_specifications(selected_model='ST100W',text='TYPE ST63W ST100W ST130W\nPOWER 21.54kw 23.74kw 27.52kw',source={'url':'u'})
    assert not r['specifications'] and any('meaning are unspecified' in u['reason'] for u in r['unresolved'])


def f12_machine(text,rows=None):
    pages=f12_page(rows,text) if rows else None
    return {'manufacturer':'OEM','model':'QK1327','configuration':None,
            'technical_sources':[{'text':text,'pages':pages,'configuration':None,'source':{'url':'https://oem.example/lathes'}}]}


def test_f12_main_drive_rating_is_rated_input_with_its_basis(tmp_path):
    values,gaps,_=MachineEvidence(tmp_path).parameters(f12_machine('Lathes',F12_LATHE_TABLE))
    power=values['rated_input_power']
    assert power['value']==15 and power['role']=='main_drive_rating' and 'lower-bound' in power['rating_basis']
    assert any('shaft-output rating' in g for g in gaps)


def test_f12_whole_machine_rating_outranks_main_drive_rating(tmp_path):
    rows=F12_LATHE_TABLE+[['Total power','18kw','24kw','24kw']]
    values,_,_=MachineEvidence(tmp_path).parameters(f12_machine('Lathes',rows))
    assert values['rated_input_power']['value']==24 and values['rated_input_power']['role']=='installed_power'


def test_f12_sourced_rated_power_replaces_an_operating_power_assumed_before_selection():
    # seen in a bolt run: 0.15 kW guessed, then a lathe with an 11 kW rating was picked
    from engineering_calculation_engine import prefer_sourced_rated_power
    lathe={'manufacturer':'YHPM','model':'QK1313','configuration':None}
    rated={'value':11.,'unit':'kW','origin':'sourced','machine':lathe,'rating_basis':'Main-drive rating'}
    energy={'id':'energy','model':'operating_power_energy','bindings':{'duration':'@time.duration'},
            'condition_assumptions':{'constant_average_input_power':'Hypothetical applicability: one part'}}
    scenarios=[{'id':'contextual_hypothesis','assumptions':{'load_factor':{'value':1.,'unit':'1'},
                'operating_input_power':{'value':.15,'unit':'kW','machine':{'manufacturer':'Hypothetical equipment'}}}}]
    requests,switched=prefer_sourced_rated_power([energy],{'rated_input_power':rated},lathe,scenarios)
    assert requests[0]['model']=='rated_power_scenario' and requests[0]['bindings']=={'duration':'@time.duration'}
    assert requests[0]['condition_assumptions']=={'load_factor_applies_to_electrical_input':'Hypothetical applicability: one part'}
    assert switched['rated_input_power']['value']==11.
    # not for another machine's rating, an unsourced one, or without a load factor
    other={'manufacturer':'OEM','model':'X1','configuration':None}
    assert prefer_sourced_rated_power([energy],{'rated_input_power':rated},other,scenarios)[1] is None
    assert prefer_sourced_rated_power([energy],{'rated_input_power':dict(rated,origin='assumption')},lathe,scenarios)[1] is None
    assert prefer_sourced_rated_power([energy],{'rated_input_power':rated},lathe,[{'id':'s','assumptions':{}}])[1] is None
    # a sourced operating power stays
    sourced_operating={'value':6.,'unit':'kW','origin':'sourced','machine':lathe}
    assert prefer_sourced_rated_power([energy],{'rated_input_power':rated,'operating_input_power':sourced_operating},lathe,scenarios)[1] is None


def f12_laser_page(*lines):
    return {'manufacturer':'OEM','model':'LX-30','configuration':None,
            'technical_sources':[{'text':'\n'.join(lines),'pages':None,'configuration':None,'source':{'url':'https://oem.example/lx30'}}]}


def test_f12_laser_output_with_stated_efficiency_gives_laser_source_input(tmp_path):
    values,gaps,_=MachineEvidence(tmp_path).parameters(f12_laser_page('LX-30 laser power: 6 kW','LX-30 electro-optical conversion efficiency: 40%'))
    power=values['rated_input_power']
    assert power['value']==15 and power['origin']=='derived_from_sources' and power['role']=='laser_source_input'
    assert power['derivation']['laser_output']['value']==6 and power['derivation']['efficiency']['value']==0.4
    assert 'conversion efficiency' in power['derivation']['efficiency']['quote']
    assert any('laser source only' in g for g in gaps)


def test_f12_no_stated_efficiency_or_another_models_efficiency_leaves_input_unknown(tmp_path):
    values,gaps,_=MachineEvidence(tmp_path).parameters(f12_laser_page('LX-30 laser power: 6 kW'))
    assert 'rated_input_power' not in values and any('no stated efficiency' in g for g in gaps)
    values,_,_=MachineEvidence(tmp_path/'b').parameters(f12_laser_page('LX-30 laser power: 6 kW','LX-30 and LX-40 electro-optical efficiency 40%'))
    assert 'rated_input_power' not in values


def test_f12_efficiency_stated_as_a_bound_is_flagged(tmp_path):
    values,gaps,_=MachineEvidence(tmp_path).parameters(f12_laser_page('LX-30 laser power: 6 kW','LX-30 wall-plug efficiency ≥ 30%'))
    assert values['rated_input_power']['derivation']['efficiency']['qualifier']=='≥'
    assert any('is a bound' in g for g in gaps)


def test_f12_energy_from_derived_laser_input_states_its_narrower_boundary():
    from engineering_models import energy_boundary
    derived={'value':15,'unit':'kW','origin':'derived_from_sources','role':'laser_source_input','derivation':{'formula':'x'},'evidence':{'quote':'LX-30 laser power: 6 kW'}}
    boundary=energy_boundary('rated_power_scenario',{'rated_input_power':derived})
    assert boundary['class']=='laser_source_input' and boundary['derivation']=={'formula':'x'}
    assert any('chiller' in v for v in boundary['not_modelled'])
