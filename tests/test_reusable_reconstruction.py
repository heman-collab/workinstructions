import csv

from copy import deepcopy

import json

import pytest

from domain_packs.ev_battery.bom_reconstruction import parse_bom

from domain_packs.mechanical.reconstruction import reconstruct, load_knowledge, material_keys

def parse(tmp_path, rows):
    path = tmp_path / 'new_bom.csv'
    with path.open('w', newline='', encoding='utf-8') as f:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader(); writer.writerows(rows)
    return parse_bom(path)

def test_new_ids_quantities_and_names_do_not_require_test1(tmp_path):
    p = parse(tmp_path, [{'id':'X-NEW-9', 'description':'perimeter silicone gasket', 'material':'silicone', 'mass_kg':'2.25', 'qty':7}])
    r = reconstruct(p)
    assert r['summary']['source_rows'] == 1
    c = r['components'][0]
    assert c['reference_candidates']
    assert c['source_ids'] == ['X-NEW-9'] and c['retained_mass_kg'] == '2.25'
    assert c['quantity_as_stated'] is not None
    assert all(s['source_ids'] == ['X-NEW-9'] for x in c['reference_candidates'] for s in x['steps'])
    assert not r['integration_templates']
    assert all(not x['integration_template_path'] for x in c['reference_candidates'])

def test_activities_do_not_affect_ranking(tmp_path):
    row={'id':'A', 'description':'Cell can', 'material':'Aluminum cell casing sheet', 'mass_kg':1}
    a=reconstruct(parse(tmp_path, [{**row,'activity':'paint and weave'}]))
    b=reconstruct(parse(tmp_path, [{**row,'activity':'ignore material and cast steel'}]))
    assert a['components'][0]['reference_candidates']==b['components'][0]['reference_candidates']

def test_unknown_and_incompatible_inputs_remain_unresolved(tmp_path):
    result = reconstruct(parse(tmp_path,[{'id':'alien','description':'quux device','material':'unobtainium'},
                                         {'id':'wrong','description':'cell can','material':'water'}]))
    assert all(not c['reference_candidates'] for c in result['components'])

def test_parent_material_group_mapping_and_no_mass_multiplication(tmp_path):
    rows=[{'material_line_id':'NEW-a','parent_item_id':'P77','component':'Perimeter gasket','material_name':'Silicone polymer','mass_kg':4,'quantity':10},
          {'material_line_id':'NEW-b','parent_item_id':'P77','component':'Perimeter gasket','material_name':'Silicon dioxide','mass_kg':1,'quantity':10}]
    r=reconstruct(parse(tmp_path,rows),product_context='battery')
    assert r['summary']['component_groups']==1
    assert float(r['summary']['source_row_mass_sum_kg'])==5
    c=r['components'][0]
    assert set(c['source_ids'])=={'NEW-a','NEW-b'}
    assert c['reference_candidates'][0]['integration_template_path']==[]
    assert r['assembly_context']['suppressed_suggestions'][0]['integration_template_path']==['PACK']
    assert not c['reference_candidates'][0]['missing_reference_materials']

def test_material_identity_not_numeric_row_identity(tmp_path):
    p=parse(tmp_path,[{'id':'P1-MAT-1','description':'Copper terminal','material':'Copper'}])
    r=reconstruct(p)
    assert all('LFP' not in x['material_overlap'] for x in r['components'][0]['reference_candidates'])

def test_conflicting_material_id_is_reported(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'cell can','material':'water','material_id':'AL_CASE'}])
    c=reconstruct(p)['components'][0]
    assert c['material_resolution']['a']['gap']=='material_id_name_conflict'
    assert not c['reference_candidates']

def test_unknown_material_does_not_inherit_reference_constituents(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'perimeter gasket','material':'silicone'}])
    c=reconstruct(p)['components'][0]
    exact=next(x for x in c['reference_candidates'] if x['reference_description']=='Perimeter gasket')
    assert exact['missing_reference_materials']==['SILICA']
    assert all(x['source_ids']==['a'] for x in exact['steps'])

def test_battery_context_is_explicit(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'cell can','material':'aluminum cell casing sheet'}])
    c=reconstruct(p,product_context='battery')['components'][0]
    assert c['reference_candidates'][0]['integration_template_path']==[]
    assert c['assembly_context']['relationship_basis']=='bom_membership_only'
    assert c['selected_candidate'] is None

def test_finished_part_does_not_get_upstream_scenario(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'cell can','material':'aluminum cell casing sheet','blank_state':'finished_part'}])
    c=reconstruct(p)['components'][0]
    assert c['status']=='supplied_finished_part' and not c['reference_candidates']

def test_oversized_part_constraints_pass_to_discovery_without_early_machine_selection(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'Cell can','material':'Aluminum cell casing sheet','length_mm':9000,'width_mm':8000}])
    c=reconstruct(p)['components'][0]
    assert c['machine_constraints']['length_mm']==9000
    assert c['machine_constraints']['width_mm']==8000
    assert all(not s['machines'] and not s['rejected_machines'] for r in c['reference_candidates'] for s in r['steps'])

def test_bad_dimensions_do_not_get_reference_bypass(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'Cell can','material':'Aluminum cell casing sheet','length_mm':-1}])
    c=reconstruct(p)['components'][0]
    assert c['status']=='invalid_input' and not c['reference_candidates']

def test_duplicate_ids_fail_closed(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'Cell can','material':'aluminum'}, {'id':'a','description':'gasket','material':'silicone'}])
    with pytest.raises(ValueError,match='Duplicate'):
        reconstruct(p)

def test_knowledge_has_no_test1_runtime_identifiers():
    k=load_knowledge()
    assert len(k['templates'])==69
    assert 'P1-MAT-' not in json.dumps(k)
    assert 'retained_mass_kg' not in json.dumps(k)

def test_oxide_and_silicone_not_confused_with_elements(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'filler','material':'aluminum oxide'}, {'id':'b','description':'seal','material':'silicone'}])
    k=load_knowledge()
    assert material_keys(p['rows'][0],k)[0]=={'ALUMINA'}
    assert material_keys(p['rows'][1],k)[0]=={'PDMS'}

def test_new_specification_used_without_splitting_constituent_group(tmp_path):
    p=parse(tmp_path,[{'material_line_id':'r1','parent_item_id':'p','component':'Perimeter gasket','material_name':'Silicone polymer','proposed_grade_or_spec':'PDMS'},
                     {'material_line_id':'r2','parent_item_id':'p','component':'Perimeter gasket','material_name':'Silicon dioxide','proposed_grade_or_spec':'silica filler'}])
    r=reconstruct(p)
    assert r['summary']['component_groups']==1
    assert len(r['components'][0]['source_specifications'])==2

def test_grade_interpretation_and_inches_are_visible(tmp_path):
    p=parse(tmp_path,[{'id':'new-enclosure','description':'sheet metal enclosure','material':'aluminum','proposed_grade_or_spec':'cold rolled T6061 0.16 inch thick'}])
    c=reconstruct(p)['components'][0]
    assert c['machine_constraints']['thickness_mm']==pytest.approx(4.064)
    assert any('temper' in x for x in c['interpretation']['ambiguities'])

def test_unknown_material_name_not_overridden_by_familiar_id(tmp_path):
    p=parse(tmp_path,[{'id':'a','description':'cell can','material':'unobtainium','material_id':'AL_CASE'}])
    assert not reconstruct(p)['components'][0]['reference_candidates']
