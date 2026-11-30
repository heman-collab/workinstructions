"""Node 10: UI transport to real joining owner, including unresolved evidence."""
import json
import pytest
from work_instruction import welding_input_bridge as bridge, workflow_runtime as runtime
from work_instruction import assembly_joint_rules as rules
import test_wi_assembly_joint_rules as native
from test_wi_standalone import server, request


@pytest.fixture
def case():
    req = native.request(tool=False, transform=native.welding)
    spec = req.specifications[0]
    template = spec.procedure.validated_replace(applicable_joint_ids=(),
        applicability='unresolved', qualification_required=None, qualification=None,
        qualification_basis=())
    supplied = bridge.WeldingInput(record_id='supplied-welds', revision='1',
        connections=req.connections.as_reference(), procedure_template=template,
        method_status='declared', scopes=(bridge.WeldScope(joint_id=spec.joint_id,
            query_ids=spec.query_ids, occurrence_ids=spec.occurrence_ids,
            evidence=spec.evidence),))
    return req, supplied


def test_scoped_weld_reaches_validator_with_unresolved_qualification(case):
    req, supplied = case
    specs = bridge.bind_welding_input(supplied, req.connections, req.context)
    spec = specs[0]
    assert spec.procedure.applicable_joint_ids == (spec.joint_id,)
    assert spec.procedure.occurrence_ids == spec.occurrence_ids
    assert spec.procedure.fields == supplied.procedure_template.fields
    assert spec.source_bindings == supplied.procedure_template.source_bindings
    result = rules.validate_joining(native.update(req, specifications=specs))
    assert result.specifications[0].status == 'incomplete'
    assert {'wps_applicability','wps_qualification_requirement','missing_requirement_scope'} <= {
        f.code for f in result.specifications[0].findings}


@pytest.mark.parametrize('defect', ['connection','source','query','members','evidence','applicability','procedure_scope'])
def test_stale_or_unscoped_welding_is_rejected(case, defect):
    req, supplied = case
    if defect == 'connection': supplied = supplied.validated_replace(connections=supplied.connections.model_copy(update={'revision':'stale'}))
    if defect == 'source': supplied = supplied.validated_replace(procedure_template=supplied.procedure_template.validated_replace(
        source_bindings=(supplied.procedure_template.source_bindings[0].model_copy(update={'revision':'stale'}),)))
    if defect in {'query','members','evidence'}:
        scope = supplied.scopes[0]
        changes = {'query': {'query_ids':('unknown',)}, 'members': {'occurrence_ids':('unknown','other')},
            'evidence': {'evidence':(scope.evidence[0].model_copy(update={'revision':'stale'}),)}}[defect]
        supplied = supplied.validated_replace(scopes=(scope.validated_replace(**changes),))
    if defect == 'applicability': supplied = supplied.validated_replace(procedure_template=supplied.procedure_template.validated_replace(applicability='declared_applicable'))
    if defect == 'procedure_scope': supplied = supplied.validated_replace(procedure_template=supplied.procedure_template.validated_replace(applicable_joint_ids=('other-joint',)))
    with pytest.raises(ValueError): bridge.bind_welding_input(supplied, req.connections, req.context)


def test_native_runtime_transports_welding_and_rejects_competing_inputs(case, tmp_path, monkeypatch):
    req, supplied = case
    session = runtime.NativeRun(tmp_path/'source.step',tmp_path/'run',{'welding':supplied.model_dump(mode='json')})
    session.products.update(wi_interfaces=req.connections, settings=req.settings)
    monkeypatch.setattr(session,'context',lambda:req.context)
    module, actual, _ = session.request_for(runtime.BY_ID['wi_joint_rules'])
    assert actual.specifications == bridge.bind_welding_input(supplied,req.connections,req.context)
    assert module.validate_joining(actual).specifications[0].status == 'incomplete'
    with pytest.raises(ValueError,match='not both'):
        runtime.NativeRun(tmp_path/'source.step',tmp_path/'conflict',{'welding':{},
            'owners':{'wi_joint_rules':{'request':{'specifications':[]}}}})


def test_revised_input_changes_bound_record_fingerprint(case):
    req, supplied = case
    first = bridge.bind_welding_input(supplied,req.connections,req.context)[0]
    revised = supplied.validated_replace(revision='2',method_status='proposed')
    second = bridge.bind_welding_input(revised,req.connections,req.context)[0]
    assert first.record_id == second.record_id and first.as_reference() != second.as_reference()
    assert second.method_status == 'proposed'


def test_ui_exposes_native_welding_schema(server):
    service, _ = server
    status, raw, headers = request(service,'/api/workflow/welding/schema')
    assert status == 200 and json.loads(raw) == bridge.WeldingInput.model_json_schema()
    assert 'scoped-welding-input-schema.json' in headers['Content-Disposition']
    assert b'/api/workflow/welding/schema' in request(service,'/')[1]
