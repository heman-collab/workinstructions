import pytest
from work_instruction import assembly_action_plan as actions
import test_wi_action_program_samples as sample

def test_missing_semantics_explicit_and_supported_actions_have_checks():
    missing=actions.build_catalogue(sample.raw_request())
    assert all(a.kind=='unsupported' for a in missing.catalogue.actions)
    plan=sample.plan()
    assert all(a.kind!='unsupported' for a in plan.catalogue.actions)
    assert all(s.effects and s.checks for s in plan.semantics)
    assert not any(a.depends_on for a in plan.catalogue.actions)

def test_constraint_attachment_keeps_exact_ids_and_revisions():
    plan=sample.plan(); result=actions.attach_constraints(plan,sample.constraints())
    assert result.plan.catalogue==plan.catalogue

def test_changed_semantics_invalidate_completed_work_without_rewriting_history():
    req=sample.request(); old=sample.plan(); d=req.definitions[0]
    changed=d.validated_replace(completion_conditions=(d.completion_conditions[0].validated_replace(description='Revised criterion'),))
    new=actions.build_catalogue(req.validated_replace(definitions=(changed,*req.definitions[1:]),previous=old,completed_actions=(old.catalogue.actions[0].as_reference(),)))
    assert [a.record_id for a in new.catalogue.actions]==[a.record_id for a in old.catalogue.actions]
    assert new.invalidated_actions and new.completed_work_reviews
    assert old.catalogue.actions[0].as_reference() in new.completed_work_reviews

def test_catalogue_rejects_duplicate_fragment_and_unknown_definition():
    req=sample.request(); f=actions._fragments(req)[0]
    with pytest.raises(ValueError,match='Duplicate'): actions.build_catalogue(req.validated_replace(fragments=(f,f)))
    with pytest.raises(ValueError,match='unknown'): actions.build_catalogue(req.validated_replace(definitions=(req.definitions[0].validated_replace(semantic_key='unknown'),)))

def test_action_effects_cannot_escape_scope_or_turn_position_into_join():
    req=sample.request(); d=next(d for d in req.definitions if d.semantic_key.startswith('position:'))
    effect=d.effects.validated_replace(occurrences=(d.effects.occurrences[0].validated_replace(attachment='joined'),))
    with pytest.raises(ValueError,match='Placement'): actions.build_catalogue(req.validated_replace(definitions=tuple(x if x!=d else d.validated_replace(effects=effect) for x in req.definitions)))

def test_no_downstream_geometry_or_joining_derivation(monkeypatch):
    req=sample.request()
    def fail(*a,**k): raise AssertionError('Forbidden owner redispatch')
    monkeypatch.setattr(actions.geometry,'_derive',fail)
    monkeypatch.setattr(actions.joining.validator,'_derive',fail)
    assert actions.build_catalogue(req).catalogue.actions

def test_forged_plan_cannot_be_attached_or_consumed():
    plan=sample.plan(); altered=plan.validated_replace(issues=())
    # If there were no issues, change an unambiguous owner field instead.
    altered=altered.validated_replace(revision='forged')
    with pytest.raises(ValueError,match='Unverified'): actions.attach_constraints(altered,sample.constraints())
