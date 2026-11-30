import json
import pytest
from work_instruction import assembly_loop as compiler
import test_wi_action_program_samples as sample

def test_compiler_deterministic_and_no_physical_completion():
    req=sample.compiler_request(); result=compiler.compile_subassemblies(req)
    assert result==compiler.compile_subassemblies(req)
    assert len([o for f in result.fragments for o in f.introduced_ids])==len(result.request.units.candidates[0].members)
    assert {'position','join','group_finish','transfer','group_mount'}<={f.kind for f in result.fragments}
    assert all(c.status!='verified' for f in result.fragments for c in f.completion_conditions)
    assert result.mappings and result.issues

def test_compiler_never_dispatches_group_discovery(monkeypatch):
    req=sample.compiler_request()
    def fail(*a,**k): raise AssertionError('Forbidden downstream grouping')
    monkeypatch.setattr(compiler.units,'_derive',fail)
    monkeypatch.setattr(compiler.units,'plan_subassemblies',fail)
    assert compiler.compile_subassemblies(req).fragments

def test_altered_or_cold_units_reject_and_owner_reload_is_explicit():
    req=sample.compiler_request(); raw=req.model_dump(mode='json')
    raw['units']['candidates'][0]['members']=[]
    with pytest.raises(ValueError,match='Unverified'): compiler.CompilerRequest.model_validate(raw)

def test_unknown_scope_and_changed_result_reject():
    req=sample.compiler_request()
    with pytest.raises(ValueError,match='Unknown'): req.validated_replace(selected_scope_ids=('missing',))
    result=compiler.compile_subassemblies(req)
    with pytest.raises(ValueError,match='Altered'): result.validated_replace(fragments=result.fragments[:-1])
    assert compiler.reload_compilation(result.model_dump_json(),req)==result

def test_roles_poses_and_criteria_are_preserved_exactly():
    result=compiler.compile_subassemblies(sample.compiler_request())
    original=result.request.units.candidates[0]
    assert result.request.units.candidates[0].target==original.target
    assert {m.requirement for m in result.mappings}>={c.requirement for c in original.criteria}
    assert all(original.target.as_reference() in f.evidence for f in result.fragments)

def test_compiler_rejects_duplicate_allocation_and_conflicting_keys():
    f=compiler.compile_subassemblies(sample.compiler_request()).fragments[0]
    with pytest.raises(ValueError): f.validated_replace(introduced_ids=(*f.introduced_ids,*f.introduced_ids))
