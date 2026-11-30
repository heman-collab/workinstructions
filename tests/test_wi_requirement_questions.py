"""Node 9: real reconciliation -> correlated question -> owner answer checks."""
import pytest
from work_instruction import assembly_requirements as owner, plan
from work_instruction.requirement_questions import questions_for_reconciliations
from work_instruction.assembly_contracts import check_answer_binding, InformationAnswer
import test_wi_assembly_requirements as samples
from types import SimpleNamespace

@pytest.mark.parametrize('state,expected',[('declared',0),('proposed',1),('unresolved',1)])
def test_questions_preserve_native_evidence_class_and_expected_units(state,expected):
    record=samples.obs(status=state,**({'value':None,'unresolved_reason':'Value not supplied'} if state=='unresolved' else {}))
    result=owner.reconcile_requirements(samples.req(record))
    questions=questions_for_reconciliations((result,),result.request.context,'reconcile')
    assert len(questions)==expected
    if questions:
        q=questions[0]
        assert q.requesting_owner=='plan_contract'
        assert q.request==result.request.context.request
        assert q.source_bindings==result.request.context.sources
        assert q.revision==result.fingerprint()
        assert q.affected[0].object_id=='shaft'
        assert q.affected[0].field=='diameter'
        if state=='proposed':assert q.expected_type=='number' and q.expected_unit=='mm'
    assert result.completeness=='not_assessed'


def test_changed_observations_invalidate_question_revision_and_stale_answer():
    first=owner.reconcile_requirements(samples.req(samples.obs(status='proposed')))
    second=owner.reconcile_requirements(samples.req(samples.obs(value=18,status='proposed')))
    q1=questions_for_reconciliations((first,),first.request.context,'reconcile')[0]
    q2=questions_for_reconciliations((second,),second.request.context,'reconcile')[0]
    assert q1.question_id==q2.question_id and q1.revision!=q2.revision
    answer=InformationAnswer(answer_id='answer',question_id=q1.question_id,question_revision=q1.revision,
        request=q1.request,source_bindings=q1.source_bindings,value=16,unit=q1.expected_unit,provider_id='test engineer',
        evidence_references=(samples.ref('answer-source'),))
    with pytest.raises(ValueError):check_answer_binding(q2,answer)


def test_conflicting_sources_produce_question_without_selecting_a_winner():
    request=samples.req(samples.obs(),samples.obs('bom-diameter',18,status='declared',sources=(samples.source('bom'),)))
    call=SimpleNamespace(record_id='call',context=request.context,operation='reconcile',
        dependencies=(SimpleNamespace(reconciliation_requests=(request,)),),as_reference=lambda:samples.ref('call'))
    response=plan._default_requirements(SimpleNamespace(call=call)).result
    assert response.outcome=='needs_information' and len(response.questions)==1
    assert response.reconciliations[0].requirements[0].status=='conflict'
    assert response.questions[0].requesting_owner=='plan_contract'
    assert 'explicit resolution' in response.questions[0].acceptance_basis


def test_question_scope_cannot_be_rebound_to_another_revision():
    result=owner.reconcile_requirements(samples.req(samples.obs(status='proposed')))
    with pytest.raises(ValueError):
        questions_for_reconciliations((result,),result.request.context.validated_replace(assembly_revision='B'),'reconcile')


def test_duplicate_source_request_scopes_are_not_silently_collapsed():
    result=owner.reconcile_requirements(samples.req(samples.obs(status='proposed')))
    with pytest.raises(ValueError,match='Duplicate requirement question'):
        questions_for_reconciliations((result,result),result.request.context,'reconcile')


def test_actual_conveyor_6061_and_thickness_declarations_retain_authority(tmp_path):
    import json
    from pathlib import Path
    from hashlib import sha256
    import cad_assembly_structure as structure_owner
    from work_instruction.workflow_runtime import NativeRun
    from work_instruction.assembly_contracts import ContractContext, SourceBinding, VersionedRecord
    root=Path(__file__).resolve().parents[1]
    path=root/'Conveyor_A_Engineering_Inputs.json'
    content=path.read_bytes();digest=sha256(content).hexdigest()
    captured=json.loads((root/'outputs/integration-conveyor-bom/9e55219b57a54e37a3d6a6619364353f/cad_structure.json').read_text(encoding='utf-8'))
    structure=structure_owner.StructureResult.model_validate(captured)
    input_record=VersionedRecord(record_id='captured-engineering-inputs',revision=digest)
    context=ContractContext(assembly_id='conveyor-input-acceptance',assembly_revision=structure.revision,
        request=VersionedRecord(record_id='input-acceptance',revision='1').as_reference(),sources=(
            SourceBinding(source_id='cad',revision=structure.revision,content_sha256=structure.revision),
            SourceBinding(source_id='engineering-inputs',revision=digest,content_sha256=digest)),
        settings=(),dependencies=(input_record.as_reference(),structure.as_reference()))
    session=NativeRun(tmp_path/'unused.step',tmp_path/'input-audit',json.loads(content))
    session.products.update(input_record=input_record,cad_structure=SimpleNamespace(result=structure))
    session.context=lambda:context
    requests=session.requirement_requests(context)
    assert len(requests)==9
    results=tuple(owner.reconcile_requirements(r) for r in requests)
    for result in results:
        material=next(r for r in result.requirements if r.property=='material')
        grade=next(r for r in result.requirements if r.property=='material_grade')
        assert material.value=='aluminum' and material.status=='resolved' and material.evidence_state=='supplied'
        assert grade.value=='6061' and grade.status=='resolved' and grade.evidence_state=='supplied'
        thickness=next(r for r in result.requirements if r.property=='material_thickness')
        assert thickness.value==3.175 and thickness.unit=='mm' and thickness.status=='resolved'
        assert thickness.evidence_state=='supplied'
        assert thickness.observations[0].original.value==0.125
        assert thickness.observations[0].original.unit=='inch'
        temper=next(r for r in result.requirements if r.property=='material_temper')
        assert temper.value is None and temper.status=='provisional' and temper.evidence_state=='proposed'
        assert temper.observations[0].original.value=='T6'
        assert result.completeness=='not_assessed'
    questions=questions_for_reconciliations(results,context,'reconcile')
    assert len(questions)==9 and all(q.affected[0].field=='material_temper' for q in questions)
    assert path.read_bytes()==content


def test_feature_question_retains_part_and_feature_scope_without_invalid_object_kind():
    record=samples.obs(owner_id='hole-1',status='proposed')
    result=owner.reconcile_requirements(samples.req(record,feature_ids=('hole-1',)))
    question=questions_for_reconciliations((result,),result.request.context,'reconcile')[0]
    assert question.affected[0].kind=='input_field'
    assert question.affected[0].object_id=='hole-1'
    assert question.affected[0].field=='diameter'
    assert question.blocking_scope=='requirement:hole-1:diameter'


@pytest.mark.parametrize('state',['proposed','unresolved'])
def test_generated_question_reuses_original_answer_owner_without_changing_verdict(state):
    observation=samples.obs(status=state,**({'value':None,'unresolved_reason':'Value not supplied'} if state=='unresolved' else {}))
    supplied=samples.answer_request(observation)
    original=owner.validate_requirement_answer(supplied)
    question=questions_for_reconciliations((supplied.reconciliation,),supplied.current_context,'reconcile')[0]
    assert question.expected_type=='number' and question.expected_unit=='mm'
    answer=supplied.answer.validated_replace(question_id=question.question_id,question_revision=question.revision)
    result=owner.validate_requirement_answer(supplied.validated_replace(question=question,answer=answer))
    assert result.verdict==original.verdict
    assert result.evidence_status==original.evidence_status
    assert result.evaluation==original.evaluation
