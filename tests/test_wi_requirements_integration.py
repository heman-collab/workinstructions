"""Node 4 connections, including the supplied nine-component BOM regression."""
import ast
import importlib
import json
import shutil
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from app.services.bom_parser import parse_bom
from tools import build_work_instruction_integration_ledger as inventory
from work_instruction import plan, assembly_requirements as requirements, contract_core
from work_instruction import cad_bom_matcher as matcher
from work_instruction.workflow_runtime import NativeRun
import test_wi_assembly_requirements as evidence
import test_wi_cad_bom_matcher as matching_samples
from test_wi_standalone import server, request as http_request

ROOT = Path(__file__).resolve().parents[1]
LEDGER = inventory.build()
NODES = {n['id']:n for n in LEDGER['nodes']}
EDGES = [e for e in LEDGER['connections'] if e['target']=='plan_contract' and e['architecture'].get('kind')=='dependency']
RECONCILIATION_IMPORTS = {'LINK188', 'LINK308', 'LINK364'}

@pytest.mark.parametrize('edge', EDGES, ids=[e['id'] for e in EDGES])
def test_frozen_dependency_has_explicit_current_implementation_mapping(edge):
    # The other 25 frozen imports used only routing_requirements.ContractModel.
    # Their rebuilt equivalent is the neutral contract_core base, not a solver call.
    expected = 'assembly_requirements' if edge['id'] in RECONCILIATION_IMPORTS else 'contract_core'
    owner = requirements if expected=='assembly_requirements' else contract_core
    found = []
    for file in NODES[edge['source']]['implementation_files']:
        if not file.endswith('.py'): continue
        tree=ast.parse((ROOT/file).read_text(encoding='utf-8-sig'))
        declarations=[n for n in ast.walk(tree) if isinstance(n,ast.ImportFrom) and n.module and n.module.endswith(expected)]
        module=importlib.import_module(file.removesuffix('.py').replace('/','.'))
        if expected=='assembly_requirements':
            for declaration in ast.walk(tree):
                if isinstance(declaration,ast.ImportFrom) and declaration.module is None:
                    for alias in declaration.names:
                        if alias.name==expected:
                            assert getattr(module,alias.asname or alias.name) is owner
                            found.append(alias.name)
        elif hasattr(module,'VersionedRecord'):
            assert issubclass(module.VersionedRecord,contract_core.ContractModel)
            local_models=[c for c in vars(module).values() if isinstance(c,type) and c.__module__==module.__name__ and issubclass(c,module.VersionedRecord)]
            assert local_models
            found.extend(c.__name__+' -> VersionedRecord -> ContractModel' for c in local_models)
        for declaration in declarations:
            for alias in declaration.names:
                if expected=='contract_core' and alias.name!='ContractModel': continue
                assert getattr(module,alias.asname or alias.name) is getattr(owner,alias.name)
                found.append(alias.name)
    assert found, edge['id']


def test_relocated_contract_preserves_evidence_and_rejects_mutation():
    class Evidence(contract_core.ContractModel):
        label: str
        amount: float
    record=Evidence(label=' original source text ',amount=1)
    assert record.label==' original source text '
    with pytest.raises(ValidationError): Evidence(label='x',amount=float('nan'))
    with pytest.raises(ValidationError): Evidence(label='x',amount=1,extra=True)
    with pytest.raises(ValidationError): record.label='changed'
    assert record.validated_replace(amount=2).fingerprint()!=record.fingerprint()


def conveyor_bom(tmp_path):
    original=ROOT/'Conveyor_A_Mechanical_BOM.xlsx'
    directory=tmp_path/'captured';directory.mkdir()
    captured=directory/'bom.xlsx';shutil.copyfile(original,captured)
    session=NativeRun(tmp_path/'unused.step',directory,{'bom':{'path':str(captured)}})
    session.products['sources']=()
    session.prepare_bom()
    return session, original


def test_actual_bom_reaches_native_preparation_with_nine_source_bound_rows(tmp_path):
    session,original=conveyor_bom(tmp_path)
    bom=session.products['parse'];raw=json.loads(bom.original_json)
    assert len(bom.rows)==9
    assert [r.part_id for r in bom.rows]==['PRT0001','FR-CROSS1','FR-CROSS2','FR-CROSS3','FR-RAIL2','FR-LEG1','FR-LEG2','FR-LEG3','FR-LEG4']
    assert sum(r.quantity.value for r in bom.rows)==9
    assert all(r.quantity.basis=='per_assembly' for r in bom.rows)
    assert all(r.quantity.unit=='stonair_piece' for r in bom.rows)
    assert len(bom.bases)==9 and not bom.issues
    assert bom.source.content_sha256==sha256(original.read_bytes()).hexdigest()
    assert session.products['bom_originals']['bom']==original.read_bytes()
    assert raw['worksheet_context'][0]['table_range']=='A3:I12'
    assert not raw['worksheet_context'][1]['parsed_as_bom']
    assert len(raw['worksheet_context'][1]['non_bom_rows'])==13
    assert raw['rows'][0]['raw_fields']['X (mm)']==1200
    assert all('unresolved_material' in r['gaps'] for r in raw['rows'])
    assert raw['rows'][0]['evidence_reference'].endswith('sheet:Parts BOM:row:4')
    assert all('Qty / assembly' in b.explanation for b in bom.bases)


def test_actual_bom_unknown_material_reaches_reconciliation_without_becoming_a_material(tmp_path):
    session,_=conveyor_bom(tmp_path);bom=session.products['parse']
    _,structured,metadata,_=matching_samples.prepared()
    context=matching_samples.context(structured.result,metadata,bom)
    request=matcher.MatchingRequest(record_id='actual-bom-matching',revision='1',structure=structured.result,
        bom=bom,context=context,engine=matcher.engine_stamp())
    matched=matcher.build_matching(request,structured,metadata,session.products['bom_originals']).result
    assert len(matched.matching.property_observations)==9
    assert not matched.matching.property_comparisons  # No CAD identity/association has been invented.
    for item in matched.matching.property_observations:
        observation=item.observation
        assert observation.status=='unresolved' and observation.value is None
        assert 'Unspecified in STEP' in observation.unresolved_reason
        # This is a BOM-row source assessment, never a definition-wide assertion.
        assessed=requirements.reconcile_requirements(requirements.RequirementsRequest(
            record_id='source-assessment:'+observation.owner_id,revision='1',context=context,
            part_id=observation.owner_id,part_revision=bom.source.revision,observations=(observation,)))
        assert assessed.requirements[0].status=='unresolved'
        assert assessed.requirements[0].observations[0].original==observation
        assert assessed.completeness=='not_assessed'


@pytest.mark.parametrize('header,basis',[('Qty / assembly','per_assembly'),('Quantity / parent','per_parent')])
def test_explicit_basis_header_uses_existing_measurements_and_keeps_source(tmp_path,header,basis):
    path=tmp_path/'bom.csv'
    path.write_text('id,parent id,description,'+header+',unit\nA,P,Frame leg,2,ea\n')
    parsed=parse_bom(path,use_configured_model=False)
    row=parsed['rows'][0]
    assert row['quantity_basis']['basis']==basis
    assert row['measurements']['normalized']['quantity']['value']==2
    assert row['measurements']['normalized']['quantity']['original']['source']['column']==header


def test_plain_qty_does_not_declare_assembly_basis(tmp_path):
    path=tmp_path/'bom.csv';path.write_text('id,description,qty,unit\nA,Frame leg,2,ea\n')
    row=parse_bom(path,use_configured_model=False)['rows'][0]
    assert row['quantity_basis']['basis']=='unresolved'


@pytest.mark.parametrize('value,expected',[(16,'succeeded'),(18,'needs_information')])
def test_workflow_calls_actual_reconciliation_and_preserves_source_conflicts(monkeypatch,value,expected):
    request=evidence.req(evidence.obs(),evidence.obs('bom-diameter',value,status='declared',sources=[evidence.source('bom')]))
    calls=[];original=plan.reconcile_requirements
    def observe(supplied):
        calls.append(supplied)
        return original(supplied)
    monkeypatch.setattr(plan,'reconcile_requirements',observe)
    call=SimpleNamespace(record_id='call',context=request.context,operation='reconcile',
        dependencies=(SimpleNamespace(reconciliation_requests=(request,)),),as_reference=lambda:evidence.ref('call'))
    result=plan._default_requirements(SimpleNamespace(call=call)).result
    assert calls==[request] and result.outcome==expected
    assert result.reconciliations[0].request==request
    assert not result.requirements_complete
    assert result.reconciliations[0].completeness=='not_assessed'


def test_native_requirement_transport_preserves_exact_declarations_and_scope(tmp_path):
    request=evidence.req(evidence.obs(),evidence.obs('bom-diameter',18,status='declared',sources=[evidence.source('bom')]))
    data=request.model_dump(mode='json')
    session=NativeRun(tmp_path/'unused.step',tmp_path/'run',{'requirements':[data]})
    session.products['cad_structure']=SimpleNamespace(result=SimpleNamespace(structure=SimpleNamespace(
        definitions=(SimpleNamespace(definition_id='shaft'),))))
    session.context=lambda:request.context
    assert session.requirement_requests(request.context)==(request,)
    assert session.inputs['requirements']==[data]
    data['part_id']='occurrence-with-no-definition-scope'
    data['observations']=[]
    with pytest.raises(ValueError,match='current CAD definition'):
        session.requirement_requests(request.context)


def test_native_requirements_reject_stale_request_context(tmp_path):
    request=evidence.req(evidence.obs())
    session=NativeRun(tmp_path/'unused.step',tmp_path/'run',{'requirements':[request.model_dump(mode='json')]})
    session.products['cad_structure']=SimpleNamespace(result=SimpleNamespace(structure=SimpleNamespace(
        definitions=(SimpleNamespace(definition_id='shaft'),))))
    session.context=lambda:request.context
    with pytest.raises(ValueError):
        session.requirement_requests(request.context.validated_replace(assembly_revision='changed'))


def test_native_requirement_input_shape_rejected_before_capture(tmp_path):
    with pytest.raises(ValueError,match='requirements must be an array'):
        NativeRun(tmp_path/'unused.step',tmp_path/'run',{'requirements':{}})
    assert not (tmp_path/'run').exists()


def test_requirement_schema_available_from_existing_editor(server):
    service,_=server
    status,raw,headers=http_request(service,'/api/workflow/requirements/schema')
    assert status==200
    assert json.loads(raw)==requirements.RequirementsRequest.model_json_schema()
    assert 'requirement-request-schema.json' in headers['Content-Disposition']
    assert '/api/workflow/requirements/schema' in (ROOT/'work_instruction/standalone_assets/index.html').read_text()


def test_explicit_basis_override_cannot_silently_change_source_quantity_scope(tmp_path):
    session,_=conveyor_bom(tmp_path);bom=session.products['parse']
    source=next(s for s in session.products['sources'] if s.source_id=='bom')
    wrong=bom.bases[0].validated_replace(basis='run_total')
    with pytest.raises(ValueError,match='conflicts with the source column'):
        plan.adapt_prepared_bom(json.loads(bom.original_json),source,(wrong,))


def test_real_scene_binding_delivers_explicit_request_to_native_cad_reconciliation(tmp_path):
    import test_wi_assembly_scene_adapter as scene_samples
    from work_instruction import assembly_scene_adapter as scene, cad_entry as cad
    from work_instruction.workflow_bindings import CadBindings
    scene_request,scene_runtime=scene_samples.prepared(tmp_path)
    package=scene.build_scene(scene_request,scene_runtime)
    structure=scene_runtime.catalog.structure
    part=structure.result.structure.definitions[0].definition_id
    bom_source=next(s for s in scene_request.context.sources if s.source_id==scene_request.matching.request.bom.source.source_id)
    observation=requirements.RequirementObservation(record_id='explicit-material-question',revision='1',owner_id=part,
        property='material',quantity_kind='text',value=None,unit=None,status='unresolved',purpose='physical_value',
        basis='Explicit test engineering declaration; not inferred from geometry',unresolved_reason='Material not supplied',
        sources=(requirements.RequirementSource(record=scene_request.matching.as_reference(),binding=bom_source,kind='bom'),))
    request=requirements.RequirementsRequest(record_id='explicit-part-requirements',revision='1',context=scene_request.context,
        part_id=part,part_revision=structure.result.revision,observations=(observation,))
    session=NativeRun(tmp_path/'unused.step',tmp_path/'native',{'requirements':[request.model_dump(mode='json')]})
    session.products.update(cad_structure=structure,wi_scene=package)
    session.context=lambda:scene_request.context
    call=SimpleNamespace(record_id='scene-call',stage_id='scene',owner_id='wi_scene',context=scene_request.context,
        as_reference=lambda:evidence.ref('scene-call'))
    response=CadBindings(session,None).run(SimpleNamespace(call=call))
    assert response.result.reconciliation_requests==(request,)
    assert response.result.scene==package.result.model
    reconcile_call=SimpleNamespace(record_id='reconcile-call',stage_id='reconciliation',owner_id='plan_contract',
        context=scene_request.context,dependencies=(response.result,),as_reference=lambda:evidence.ref('reconcile-call'))
    reconciled=cad._CadRun._reconcile(None,SimpleNamespace(call=reconcile_call)).result
    assert reconciled.outcome=='needs_information'
    assert reconciled.reconciliations[0].request==request
    assert reconciled.reconciliations[0].requirements[0].status=='unresolved'
    assert json.loads(reconciled.payloads[0].data_json)=={'requests':1,'completeness':'not_assessed'}
