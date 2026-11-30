"""Actual supplied weld declaration remains an unqualified, unbound proposal."""
from hashlib import sha256
import json
from pathlib import Path
from work_instruction import assembly_joint_rules as rules
from work_instruction.assembly_measurements import ConversionResult
import test_wi_assembly_joint_rules as native
ROOT=Path(__file__).resolve().parents[1]


def test_actual_proposal_retains_quarter_inch_units_and_source_bytes():
    data=json.loads((ROOT/'Conveyor_A_Welding_Proposal.json').read_text(encoding='utf-8'))
    procedure=rules.ProcedureDeclaration.model_validate(data['procedure_template'])
    conversion=ConversionResult.model_validate(data['weld_size_conversion'])
    assert data['source']['content_sha256']==sha256(Path(data['source']['location']).read_bytes()).hexdigest()
    assert conversion.request.observation.value==.25 and conversion.request.observation.unit=='inch'
    assert conversion.quantity.normalized.value==6.35 and conversion.quantity.normalized.unit=='millimeter'
    assert conversion.request.target.unit=='mm'
    assert conversion.validation_scope=='units_only' and conversion.engineering_suitability=='not_assessed'
    assert len(procedure.occurrence_ids)==9 and not procedure.applicable_joint_ids
    assert procedure.applicability=='unresolved' and procedure.qualification is None
    assert procedure.qualification_required is None
    grade=next(f for f in procedure.fields if f.name=='material_grade')
    assert grade.status=='declared' and grade.text=='6061'
    thickness=next(f for f in procedure.fields if f.name=='base_material_thickness')
    assert thickness.status=='declared' and thickness.measurement.value==0.125
    assert thickness.measurement.unit=='inch'
    converted=ConversionResult.model_validate(data['material_thickness_conversion'])
    assert converted.quantity.normalized.value==3.175
    assert converted.quantity.normalized.unit=='millimeter'
    assert converted.validation_scope=='units_only'
    assert next(f for f in procedure.fields if f.name=='thickness_range').status=='unresolved'
    assert thickness.measurement.attribution.sources==procedure.evidence
    assert procedure.source_bindings[0].content_sha256==data['source']['content_sha256']
    assert next(f for f in procedure.fields if f.name=='weld_type').text=='fillet'


def test_existing_validator_rejects_unbound_unqualified_weld_template():
    request=native.request(tool=False,transform=native.welding)
    spec=request.specifications[0]
    procedure=spec.procedure.validated_replace(applicable_joint_ids=(),applicability='unresolved',
        qualification_required=None,qualification=None,qualification_basis=())
    result=native.row(native.update(request,specifications=(spec.validated_replace(procedure=procedure),)))
    assert result.status!='complete'
    codes={f.code for f in result.findings}
    assert {'wps_scope','wps_applicability','wps_qualification_requirement'}<=codes


def test_authorized_provisional_process_is_not_a_verified_procedure_field():
    request=native.request(tool=False,transform=native.welding)
    spec=request.specifications[0]
    fields=tuple(f.validated_replace(text='GMAW',status='proposed') if f.name=='process' else f for f in spec.procedure.fields)
    procedure=spec.procedure.validated_replace(fields=fields)
    result=native.row(native.update(request,specifications=(spec.validated_replace(procedure=procedure),)))
    assert result.status!='complete'
    assert any('process' in f.path for f in result.findings)
