"""Rule-data contract checks, not a substitute for the step 07 planner tests."""
import hashlib
import json
from pathlib import Path
import pytest
from domain_packs.mechanical.capability_planner import plan_capabilities
from domain_packs.mechanical.process_requirements import validate_feature_constraints

PATH=Path(__file__).resolve().parents[1]/'backend/domain_packs/mechanical/process_capabilities.json'
DATA=json.loads(PATH.read_text())
POLICY=DATA['feature_routing']
RULES=POLICY['rules']


def candidates(goal,stock='bar',material='metal',profile=None,form=None):
    # Fixture-only catalogue lookup; production enforcement is step 07.
    return [r for r in RULES if r['goal']==goal and stock in r['stock'] and material in r['materials']
            and ('profile_types' not in r or profile in r['profile_types'])
            and ('geometric_forms' not in r or form in r['geometric_forms'])]


def test_existing_catalogue_unchanged():
    digest=hashlib.sha256(json.dumps(DATA['capabilities'],sort_keys=True).encode()).hexdigest()
    assert digest=='92973bec248a5e6ede01ef56afdcf643a8a712e360fc0aaddcbaf84c72eb0381'
    assert POLICY['legacy_capabilities_sha256']==digest


def test_legacy_route_results_still_work_and_new_rules_are_not_implicitly_active():
    old=plan_capabilities('metal',features=['external_cylindrical_surface'],stock_form='bar')
    assert old['routes'][0]['operations']==['turn']
    unsupported=plan_capabilities('metal',features=['hex_head'],stock_form='bar')
    assert unsupported['status']=='unresolved' and unsupported['routes']==[]


def test_policy_does_not_machine_existing_or_unknown_features():
    p=POLICY['feature_state_policy']
    assert p['already_present']=='retain_coverage_evidence_without_creation_operation'
    assert p['unknown']=='unresolved_no_automatic_creation_operation'
    assert p['incompatible_nominal_size']=='reject_this_stock_scenario'
    assert POLICY['unknown_precondition_policy']=='retain_as_unresolved_requirement_never_assume_true'


@pytest.mark.parametrize('rule',RULES,ids=[r['id'] for r in RULES])
def test_every_rule_has_enforceable_contract_fields_and_limits(rule):
    assert rule['operations'] and rule['materials'] and rule['stock']
    assert rule['preconditions'] and rule['limitations']
    assert rule['required_feature_state']=='transformation_required'
    assert rule['status']=='candidate_rule'
    observations=[dict(observation_id=str(i),owner_id='f',property=prop,
        quantity_kind='angle' if prop.endswith('_degrees') else 'length',
        value=10,unit='degree' if prop.endswith('_degrees') else 'mm',status='declared',
        evidence=[dict(source='engineering',reference='fixture')]) for i,prop in enumerate(rule['required_constraints'])]
    result=validate_feature_constraints(dict(part_id='p',feature_ids=['f'],observations=observations))
    assert set(result['feature_constraints']['f'])==set(rule['required_constraints'])


def test_rule_ids_unique():
    assert len({r['id'] for r in RULES})==len(RULES)


def test_shaft_method_requires_complete_cylinder():
    assert candidates('external_cylinder',form='complete_external_cylinder')[0]['operations']==['turn']
    assert not candidates('external_cylinder',form='trimmed_external_cylindrical_surface')


def test_washer_is_not_a_part_name_trigger():
    assert not candidates('washer',stock='sheet')
    assert not candidates('bolt',stock='bar')
    assert candidates('through_hole',stock='sheet',profile='straight')[0]['operations']==['drill']
    assert not any('thread' in op for r in candidates('hex_head') for op in r['operations'])


def test_hollow_rail_does_not_force_channel_machining():
    assert not candidates('rectangular_channel',stock='tube')
    assert candidates('through_hole',stock='tube',profile='straight')
    assert any(r['goal']=='rectangular_channel' for r in POLICY['unsupported'])


@pytest.mark.parametrize('profile',['stepped','compound','countersink',None])
def test_unhandled_hole_profiles_not_routed_as_straight_holes(profile):
    assert not candidates('through_hole',profile=profile)
    assert not candidates('blind_hole',profile=profile)


def test_counterbore_requires_absent_pilot_and_single_entrance():
    rule=candidates('through_hole',profile='counterbore')[0]
    assert {'pilot_hole_absent','single_counterbore_entrance'} <= set(rule['preconditions'])
    assert rule['operations']==['drill','mill']


def test_L_profile_does_not_imply_bending():
    assert candidates('L_profile',stock='billet')[0]['operations']==['mill']
    assert not candidates('L_profile',stock='sheet')


@pytest.mark.parametrize('material',['unknown','mixed','glass','elastomer'])
def test_new_machining_rules_do_not_accept_every_material(material):
    assert not candidates('hex_head',material=material)


def test_unknown_stock_and_unresolved_geometry_remain_unsupported():
    assert not candidates('pocket',stock='unknown')
    assert not candidates('revolved_surface')
    assert not candidates('joint')
