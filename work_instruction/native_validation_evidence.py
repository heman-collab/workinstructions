"""Program 24: original-payload integrity and exact applicability/coverage linkage."""
from __future__ import annotations
import json
import base64
from hashlib import sha256
from pathlib import Path
from typing import Literal
from pydantic import model_validator
from . import state_execution_checks as execution
from .assembly_contracts import ArtifactReference, MotionRequest, RecordReference, ValidationBundle, ValidationReceipt, VersionedRecord
from .state_motion_bridge import InstallationPaths
from .validation_source_bridge import OriginalSource, source_findings
from .contract_core import ContractModel, Identifier, Sha256, Text, unique

OWNER_ID = 'wi_native'


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class ArtifactBytes(ContractModel):
    artifact: ArtifactReference
    content_base64: str

    @model_validator(mode='after')
    def integrity(self):
        try: content = base64.b64decode(self.content_base64, validate=True)
        except (ValueError, TypeError) as exc: raise ValueError('Invalid original artifact encoding') from exc
        self.artifact.assert_bytes(content)
        return self


class OriginalPayload(VersionedRecord):
    receipt: ValidationReceipt
    method: RecordReference
    payload_utf8: Text
    payload_sha256: Sha256
    payload_kind: Literal['receipt', 'receipt_envelope', 'motion_assessment', 'motion_result', 'support_result', 'mounting_result', 'installation_result'] = 'receipt_envelope'
    dependencies: tuple[RecordReference, ...]
    tested_segments: tuple[Identifier, ...]
    tested_phases: tuple[Identifier, ...]
    geometry_basis: Literal['not_geometric', 'nominal_only', 'tolerance_assessed', 'unresolved']
    clearance_basis: tuple[RecordReference, ...]
    applicability_evidence: tuple[RecordReference, ...]
    limitations: tuple[Text, ...]
    artifacts: tuple[ArtifactBytes, ...] = ()

    @model_validator(mode='after')
    def integrity(self):
        if sha256(self.payload_utf8.encode('utf-8')).hexdigest() != self.payload_sha256:
            raise ValueError('Original specialist payload hash mismatch')
        def distinct_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result: raise ValueError('Duplicate JSON object key')
                result[key] = value
            return result
        try:
            data = json.loads(self.payload_utf8, object_pairs_hook=distinct_object,
                parse_constant=lambda x: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
        except (ValueError, RecursionError) as exc:
            raise ValueError('Original specialist payload must be valid finite JSON') from exc
        # Read the declared authoritative report, never search a failed report
        # recursively for a convenient passed subreceipt.
        if self.payload_kind == 'receipt':
            report = ValidationReceipt.model_validate(data)
            original = report
        elif self.payload_kind == 'receipt_envelope':
            allowed = {'receipt','method','outcome','status','coverage','assessed_segments','assessed_phases','limitations'}
            if not isinstance(data,dict) or set(data)-allowed or 'receipt' not in data:
                raise ValueError('Original payload does not contain the unchanged receipt in its declared envelope')
            original = ValidationReceipt.model_validate(data['receipt'])
            if data.get('method',self.method.model_dump(mode='json')) != self.method.model_dump(mode='json'):
                raise ValueError('Original method revision contradicts metadata')
            allowed_status = {
                'passed': {'passed','complete','verified','passed_under_stated_conditions'},
                'not_applicable': {'not_applicable','complete','verified'},
                'failed': {'failed','blocked'},
                'unresolved': {'unresolved','incomplete','partial','blocked'},
                'unsupported': {'unsupported','incomplete','partial'},
            }[self.receipt.outcome]
            for key in ('status','outcome'):
                if key in data and (not isinstance(data[key],str) or data[key] not in allowed_status):
                    raise ValueError('Original aggregate outcome/coverage contradicts its receipt or has invalid metadata')
            if 'coverage' in data and data['coverage'] != self.receipt.coverage:
                raise ValueError('Original aggregate outcome/coverage contradicts its receipt')
        else:
            if self.payload_kind in {'motion_assessment','motion_result'}:
                from .assembly_motion_validator import EngineResult
                from .state_motion_bridge import EngineAssessment
                report = (EngineAssessment if self.payload_kind == 'motion_assessment' else EngineResult).model_validate(data)
                assessment = report if self.payload_kind == 'motion_assessment' else report.assessment
                original = assessment.receipt
                if assessment.engine_revision != self.method: raise ValueError('Original motion engine revision contradicts metadata')
                if self.payload_kind == 'motion_result' and original.outcome == 'passed' and (report.unassessed_segments or any(f.outcome in {'collision','unresolved'} for f in report.findings)):
                    raise ValueError('Original motion findings contradict a passed receipt')
            elif self.payload_kind == 'support_result':
                from .state_support_bridge import SupportResult
                report = SupportResult.model_validate(data); original = report.receipt
                if original.outcome == 'passed' and (report.omitted or not report.phases or any(p.outcome != 'passed' for p in report.phases)):
                    raise ValueError('Original support findings contradict a passed receipt')
            elif self.payload_kind == 'installation_result':
                from .state_motion_bridge import InstallationResult
                report = InstallationResult.model_validate(data); original = report.receipt
                selected = [a for a in report.attempts if a.candidate == report.selected_path and a.status == 'passed']
                if original.outcome == 'passed' and (len(selected) != 1 or selected[0].assessment is None
                    or selected[0].assessment.receipt != original or selected[0].assessment.limitations):
                    raise ValueError('Original installation findings contradict a passed receipt')
            else:
                from .state_attachment_motion import MountingResult
                report = MountingResult.model_validate(data); original = report.receipt
                if original.outcome == 'passed' and (report.selected_path is None or not any(a.candidate == report.selected_path and a.status == 'passed' for a in report.attempts)):
                    raise ValueError('Original mounting findings contradict a passed receipt')
        if original != self.receipt: raise ValueError('Original payload does not contain the unchanged receipt')
        def metadata(value):
            if isinstance(value, dict):
                for key, expected in (('assessed_segments', self.tested_segments), ('assessed_phases', self.tested_phases)):
                    if key in value:
                        if not isinstance(value[key],list) or any(not isinstance(v,str) for v in value[key]):
                            raise ValueError('Invalid original assessed-scope metadata')
                        if len(set(value[key])) != len(value[key]) or set(value[key]) != set(expected):
                            raise ValueError('Original assessed scope contradicts verification metadata')
                if 'limitations' in value:
                    if not isinstance(value['limitations'],list) or any(not isinstance(v,str) for v in value['limitations']):
                        raise ValueError('Invalid original limitations metadata')
                    if not set(value['limitations']) <= set(self.limitations):
                        raise ValueError('Original limitations cannot be omitted from verification')
                for child in value.values(): metadata(child)
            elif isinstance(value, list):
                for child in value: metadata(child)
        metadata(data)
        unique((r.record_id for r in self.dependencies), 'native dependencies')
        unique(self.tested_segments, 'native tested segments')
        unique(self.tested_phases, 'native tested phases')
        unique((a.artifact.artifact_id for a in self.artifacts), 'original artifact bytes')
        if any(a.artifact not in self.receipt.original_artifacts for a in self.artifacts): raise ValueError('Supplied bytes do not belong to original receipt artifacts')
        return self


class VerificationRequest(VersionedRecord):
    execution: execution.CheckExecutionRequest
    payloads: tuple[OriginalPayload, ...]
    paths: InstallationPaths | None = None
    motions: tuple[MotionRequest, ...] = ()
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale evidence verifier')
        unique((p.receipt.check_id for p in self.payloads), 'native check payloads')
        env = self.execution.environment
        if self.paths and (self.paths.as_reference() != env.path or (self.paths.action,self.paths.before_state,self.paths.proposed_state) != (env.action,env.before_state,env.proposed_state)):
            raise ValueError('Verification paths belong to another exact proposal')
        unique((m.as_reference() for m in self.motions), 'original motions')
        for m in self.motions:
            m.assert_catalogue(self.execution.journal.plan.catalogue)
            if not self.paths or not any(c.segments == m.segments for c in self.paths.candidates): raise ValueError('Original motion differs from bound paths')
            if m.before_state != env.before_state or m.action_id != env.action.record_id: raise ValueError('Original motion targets another proposal')
            moving = execution.moving_occurrences(self.execution)
            if any(set(s.moving_occurrence_ids) != moving for s in m.segments): raise ValueError('Original motion changes moving inventory')
            target = {o.occurrence_id:o.placement for o in self.execution.proposed.occurrences if o.occurrence_id in moving}
            if {p.occurrence_id:p.placement for p in m.segments[-1].end_poses} != target: raise ValueError('Original motion changes final proposal poses')
        return self


class EvidenceFinding(VersionedRecord):
    check_id: Identifier
    status: Literal['verified', 'failed', 'unresolved', 'invalid']
    original: RecordReference | None
    reasons: tuple[Text, ...]


class VerificationResult(VersionedRecord):
    request: VerificationRequest
    bundle: ValidationBundle
    originals: tuple[OriginalPayload, ...]
    findings: tuple[EvidenceFinding, ...]
    status: Literal['verified', 'blocked', 'incomplete']
    context_originals: tuple[OriginalSource, ...] = ()
    context_findings: tuple[Text, ...] = ()
    authority: Literal['linkage_integrity_only_not_physics_or_reviewer_authentication'] = 'linkage_integrity_only_not_physics_or_reviewer_authentication'


def verify_evidence(request):
    request = VerificationRequest.model_validate(request)
    vreq = execution.validation_request(request.execution)
    payloads = {p.receipt.check_id: p for p in request.payloads}
    if set(payloads) - {c.check_id for c in vreq.checks}: raise ValueError('Payload contains an unrequested specialist check')
    applications = {a.check_id: a for a in request.execution.applicability}
    findings, bound = [], []
    for check in vreq.checks:
        p = payloads.get(check.check_id)
        reasons = list(execution.environment_gaps(request.execution))
        status = 'unresolved'
        if p is None: reasons.append('Original specialist payload missing')
        else:
            r = p.receipt
            try:
                ValidationBundle(record_id=p.record_id+':binding', revision='1', context=vreq.context, request=vreq, receipts=(r,), status='partial')
                bound.append(r)
            except ValueError as exc:
                status = 'invalid'; reasons.append(str(exc))
            app = applications.get(check.check_id)
            if app is None or app.phase in {'unresolved', 'execution'} or app.applicability == 'unresolved': reasons.append('Required planning applicability/phase is not established')
            if not set(vreq.environment) <= set(p.dependencies): reasons.append('Source/tool/environment/settings dependencies missing or stale')
            if p.method not in p.dependencies or p.method not in vreq.environment: reasons.append('Native method revision missing from current validation dependencies')
            if p.geometry_basis != check.scope.geometry_basis: reasons.append('Geometry uncertainty scope mismatch')
            segments = set(check.scope.path_segments)
            if check.owner_id in {'wi_state_motion','wi_attach'}:
                motions = [m for m in request.motions if m.as_reference() in r.evidence]
                if len(motions) != 1: reasons.append('Original exact motion and path coverage missing')
                else:
                    segments = {s.segment_id for s in motions[0].segments}
                    if request.paths.limitations or motions[0].limitations or motions[0].environment_completeness != 'owner_declared_complete': reasons.append('Original path/environment limitations remain open')
            if set(p.tested_segments) != segments or set(p.tested_phases) != set(check.scope.phases): reasons.append('Tested path segments/phases do not cover requested scope')
            if check.scope.geometry_basis in {'nominal_only', 'tolerance_assessed'} and not p.clearance_basis: reasons.append('Geometry tolerance/clearance basis missing')
            if not set(p.clearance_basis) <= set(p.dependencies): reasons.append('Clearance basis revision is not bound')
            reasons.extend(p.limitations)
            reasons.extend(r.scope.limitations)
            if r.coverage != 'full_requested_scope': reasons.append('Partial original coverage retained')
            if {a.artifact for a in p.artifacts} != set(r.original_artifacts): reasons.append('Original artifact bytes are missing; file/network locations are not fetched implicitly')
            if r.outcome == 'not_applicable':
                if app is None or app.applicability != 'not_applicable' or not p.applicability_evidence or not set(app.evidence) <= set(p.applicability_evidence) or not set(p.applicability_evidence) <= set(r.evidence):
                    reasons.append('Not-applicable lacks matching sourced specialist justification')
            elif app is not None and app.applicability == 'not_applicable': reasons.append('Native outcome conflicts with applicability declaration')
            if status != 'invalid':
                if r.outcome == 'failed': status = 'failed'
                elif r.outcome in {'passed', 'not_applicable'} and not reasons: status = 'verified'
        findings.append(EvidenceFinding(record_id=request.record_id+':'+check.check_id, revision=request.fingerprint(),
            check_id=check.check_id, status=status, original=p.as_reference() if p else None, reasons=tuple(dict.fromkeys(reasons))))
    complete = all(f.status == 'verified' for f in findings)
    blocked = any(f.status in {'failed', 'invalid'} for f in findings)
    bundle = ValidationBundle(record_id=request.record_id+':bundle', revision=request.fingerprint(), context=vreq.context,
        request=vreq, receipts=tuple(bound), status='complete' if complete else 'blocked' if blocked else 'partial')
    return VerificationResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request,
        bundle=bundle, originals=request.payloads, context_originals=request.execution.source_context,
        context_findings=source_findings(request.execution), findings=tuple(findings), status='verified' if complete else 'blocked' if blocked else 'incomplete')


def reload_verification(serialized, current_request):
    saved = VerificationResult.model_validate_json(serialized)
    if saved.request != current_request: raise ValueError('Evidence verification cannot be reused after input changes')
    expected = verify_evidence(current_request)
    if saved != expected: raise ValueError('Altered verification result')
    return saved
