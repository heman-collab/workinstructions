"""Assembly planning coordinator (wi_cad_entry).

CAD-stage preparation/dispatch only. Work-instruction workflow owns the run,
downstream coverage/recipe/rendering gates and publication. Domain owners retain
interpretation, geometry, engineering decisions, search and checkpoint execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import Annotated, Callable, Literal, Mapping, Self, get_args
from uuid import uuid4

from pydantic import Field, StrictBool, model_validator

from run_records import CheckpointReference, RunEvent, RunStore, VersionBinding
from .assembly_contracts import (ActionCatalogue, AssemblyModel, AssemblyState, CandidatePlan,
    ContractContext, InformationAnswer, InformationExchange, InformationRequest, InstructionRequest, RecordReference, RequirementRecord,
    SearchResult, SourceBinding, ValidationBundle, VersionedRecord, check_answer_binding)
from .assembly_requirements import RequirementsRequest, RequirementsResult, reconcile_requirements
from .contract_core import ContractModel, Identifier, PositiveInteger, Sha256, Text, canonical_json_bytes, unique
from .planning_settings import ConsumerId, SettingsSnapshot
from .plan import (AnswerDecision, BomPreparation, CONTEXT_OWNERS, ContextNeed, Invocation,
    OwnerBinding, OwnerPayload, OwnerResponse, OwnerResult, RequirementAssessment, RunControl,
    StageCall, WorkflowIssue, adapt_prepared_bom, instruction_reference, record_reference)

VERSION = "assembly-planning-coordinator/1"
IMPLEMENTATION = "wi-cad-entry-2"
OWNER_NAMES = MappingProxyType({
    "wi_cad_entry":"Assembly planning coordinator", "module_61":"universal_cad_interpreter.py",
    "wi_scene":"Planning scene adapter", "plan_contract":"Part requirements and evidence reconciliation",
    "wi_interfaces":"Assembly connection query", "wi_proposals":"Joining method proposals",
    "wi_reviewed_joining":"Joining specification handoff", "wi_support_bridge":"Base planning input handoff",
    "wi_base":"Base support and stability", "wi_independent":"Independent subassembly planning",
    "wi_independent_graph":"Build and mounting dependencies", "wi_geometry_actions":"Geometry-based action candidates",
    "wi_action_plan":"Assembly action catalogue", "wi_prereq_bridge":"Base-to-prerequisite handoff",
    "wi_precedence":"Prerequisite constraints", "wi_state":"Assembly state and transitions",
    "wi_execution":"Action validation coordinator", "wi_search_bridge":"Search and validation adapter",
    "wi_sequence":"Assembly sequence search", "wi_action_motion":"Standalone motion study",
    "wi_auto":"Diagnostic CAD sequence proposals",
})


@dataclass(frozen=True)
class _Stage:
    owner: str
    phase: str
    needs: tuple[str, ...]
    optional: tuple[str, ...] = ()
    context: bool = False


# The initial catalogue establishes canonical IDs before prerequisite owners use
# them; finalization attaches their constraints. This is not a planning algorithm.
STAGES = MappingProxyType({
    "interpretation":_Stage("module_61","prepare",()),
    "scene":_Stage("wi_scene","prepare",("interpretation",)),
    "reconciliation":_Stage("plan_contract","prepare",("scene",)),
    "connections":_Stage("wi_interfaces","prepare",("scene","reconciliation")),
    "joining_proposals":_Stage("wi_proposals","prepare",("scene","connections")),
    "joining":_Stage("wi_reviewed_joining","prepare",("scene","connections"),("joining_proposals",)),
    "support_input":_Stage("wi_support_bridge","prepare",("scene","connections","joining"),context=True),
    "base":_Stage("wi_base","prepare",("support_input",),context=True),
    "independent":_Stage("wi_independent","prepare",("scene","connections"),("joining","base"),True),
    "geometry_actions":_Stage("wi_geometry_actions","prepare",("scene","connections","base")),
    "catalogue_proposal":_Stage("wi_action_plan","prepare",("geometry_actions","joining"),("independent",),True),
    "base_requirements":_Stage("wi_prereq_bridge","prepare",("base","joining","catalogue_proposal"),context=True),
    "unit_requirements":_Stage("wi_independent_graph","prepare",("independent","catalogue_proposal"),context=True),
    "prerequisites":_Stage("wi_precedence","prepare",("catalogue_proposal","base_requirements"),("unit_requirements",),True),
    "catalogue":_Stage("wi_action_plan","prepare",("catalogue_proposal","prerequisites"),context=True),
    "state":_Stage("wi_state","plan",("catalogue",),context=True),
    "validation":_Stage("wi_execution","plan",("catalogue","state","prerequisites"),context=True),
    "search_request":_Stage("wi_search_bridge","plan",("scene","connections","catalogue","state","prerequisites"),context=True),
    "search":_Stage("wi_sequence","plan",("search_request","catalogue","state"),context=True),
    "standalone_motion":_Stage("wi_action_motion","plan",("scene","catalogue"),context=True),
    "diagnostic_proposal":_Stage("wi_auto","plan",("scene","connections"),("independent","base"),True),
})


def stage_scope(*targets: str) -> tuple[str, ...]:
    """Explicit requested targets plus required handoffs, in dependency order."""
    selected = set()
    def add(stage):
        if stage not in STAGES: raise ValueError(f"Unknown CAD stage: {stage}")
        selected.add(stage)
        for dependency in STAGES[stage].needs:
            if dependency not in selected: add(dependency)
    for target in targets: add(target)
    return tuple(stage for stage in STAGES if stage in selected)


class CadRecord(VersionedRecord):
    schema_version: Literal["assembly-planning-coordinator/1"] = VERSION


class CadConfiguration(CadRecord):
    stages: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    policy_references: tuple[RecordReference, ...]
    runtime_versions: Annotated[tuple[VersionBinding, ...], Field(min_length=1)]
    interpretation_schema: Text
    cache_policy: Literal["disabled", "prefer_current", "require_current"] = "disabled"
    max_owner_calls: PositiveInteger = 64

    @model_validator(mode="after")
    def scope(self) -> Self:
        unique(self.stages,"CAD stage IDs")
        unique((p.record_id for p in self.policy_references),"CAD policy references")
        unique((v.component for v in self.runtime_versions),"CAD runtime components")
        if not {"interpreter","kernel"} <= {v.component for v in self.runtime_versions}:
            raise ValueError("Declare applicable interpreter and kernel versions")
        if set(self.stages) - STAGES.keys(): raise ValueError("Unsupported CAD stage scope")
        if not {"interpretation","scene"} <= set(self.stages):
            raise ValueError("CAD planning requires interpretation and source scene preparation")
        if any(not set(STAGES[s].needs) <= set(self.stages) for s in self.stages):
            raise ValueError("Requested CAD stage omits a required dependency; use stage_scope for explicit closure")
        return self


class InterpretationKey(ContractModel):
    sources: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    source_formats: Annotated[tuple[Text, ...], Field(min_length=1)]
    interpreter_implementation: Text
    runtime_versions: tuple[VersionBinding, ...]
    configuration: RecordReference
    policy_references: tuple[RecordReference, ...]
    relevant_settings_sha256: Sha256
    interpretation_schema: Text

    @model_validator(mode="after")
    def unique_sources(self) -> Self:
        unique((s.source_id for s in self.sources),"interpretation source IDs")
        if len(self.sources)!=len(self.source_formats): raise ValueError("Each CAD source needs its declared format")
        return self


class InterpretationCache(CadRecord):
    key: InterpretationKey
    payload: OwnerPayload
    payload_sha256: Sha256
    producer_validation: RecordReference

    @model_validator(mode="after")
    def content(self) -> Self:
        if self.payload.fingerprint()!=self.payload_sha256 or self.payload.owner_schema!=self.key.interpretation_schema:
            raise ValueError("Cached interpretation content/schema differs from its declared identity")
        return self


class CacheVerdict(ContractModel):
    accepted: StrictBool
    reason: Text
    owner_validation: RecordReference


class GeometryBinding(ContractModel):
    resource_id: Identifier
    source: SourceBinding
    geometry_reference: Text
    kernel_version: Text
    owner_validation: RecordReference


class CadModelUpdate(CadRecord):
    """An owner-evidenced enrichment of the current immutable planning model."""
    base_model: RecordReference
    model: AssemblyModel
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class CadResumeReceipt(CadRecord):
    """The original state/search owner's explicit checkpoint execution status."""
    checkpoint: CheckpointReference
    status: Literal["consumed", "not_consumed"]
    reason: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class CadStageCall(CadRecord):
    parent_call: RecordReference
    instruction: InstructionRequest
    context: ContractContext
    configuration: CadConfiguration
    settings: SettingsSnapshot
    stage_id: Identifier
    owner_id: Identifier
    operation: Literal["prepare", "plan", "restore_geometry", "validate_resume"]
    dependencies: tuple[CadOwnerResult, ...]
    shared_context: tuple[OwnerResult, ...]
    bom: BomPreparation
    requirements: tuple[RequirementRecord, ...]
    declarations: tuple[InformationExchange, ...] = ()
    interpretation_key: InterpretationKey
    resume: CheckpointReference | None = None
    planning_model: AssemblyModel | None = None

    @model_validator(mode="after")
    def current_model(self) -> Self:
        if self.planning_model: self.planning_model.context.assert_extension_of(self.context)
        return self


class CadOwnerResult(CadRecord):
    stage_id: Identifier
    owner_id: Identifier
    call: RecordReference
    context: ContractContext
    outcome: Literal["succeeded","needs_information","not_checked","failed","cancelled","budget_limited"]
    payloads: tuple[OwnerPayload, ...] = ()
    interpretation: OwnerPayload | None = None
    scene: AssemblyModel | None = None
    geometry: tuple[GeometryBinding, ...] = ()
    catalogue: ActionCatalogue | None = None
    state: AssemblyState | None = None
    candidate: CandidatePlan | None = None
    search: SearchResult | None = None
    validation_bundles: tuple[ValidationBundle, ...] = ()
    requirements: tuple[RequirementRecord, ...] = ()
    requirement_assessments: tuple[RequirementAssessment, ...] = ()
    reconciliation_requests: tuple[RequirementsRequest, ...] = ()
    reconciliations: tuple[RequirementsResult, ...] = ()
    questions: tuple[InformationRequest, ...] = ()
    context_needs: tuple[ContextNeed, ...] = ()
    findings: tuple[WorkflowIssue, ...] = ()
    checkpoint: CheckpointReference | None = None
    model_update: CadModelUpdate | None = None
    resume_receipt: CadResumeReceipt | None = None

    @model_validator(mode="after")
    def bindings(self) -> Self:
        if self.stage_id not in STAGES or self.owner_id!=STAGES[self.stage_id].owner:
            raise ValueError("CAD stage must retain its exact mindmap owner")
        for values,label in [(self.geometry,"resource_id"),(self.requirements,"requirement_id"),(self.questions,"question_id"),(self.payloads,"record_id")]:
            unique((getattr(v,label) for v in values),label)
        unique((n.owner_id for n in self.context_needs),"context request owners")
        for record in (self.scene,self.catalogue,self.state,self.candidate,self.search,*self.validation_bundles):
            if record: record.context.assert_extension_of(self.context)
        for request in self.reconciliation_requests: request.context.assert_extension_of(self.context)
        for result in self.reconciliations: result.request.context.assert_extension_of(self.context)
        if self.model_update: self.model_update.model.context.assert_extension_of(self.context)
        if self.resume_receipt:
            self.resume_receipt.checkpoint.context.assert_current(self.context)
            if self.resume_receipt.checkpoint.owner_id!=self.owner_id:
                raise ValueError("Resume receipt must retain the original checkpoint owner")
        for q in self.questions:
            if q.requesting_owner!=self.owner_id or q.request!=self.context.request or set(q.source_bindings)!=set(self.context.sources):
                raise ValueError("CAD question must preserve its original owner/request/source bindings")
        if self.checkpoint:
            self.checkpoint.context.assert_current(self.context)
            if self.checkpoint.owner_id!=self.owner_id: raise ValueError("Checkpoint must come from its original state/search owner")
        permissions={"interpretation":{"module_61"},"scene":{"wi_scene"},"geometry":{"wi_scene"},
            "catalogue":{"wi_action_plan"},"state":{"wi_state"},"candidate":{"wi_sequence"},"search":{"wi_sequence"},
            "validation_bundles":{"wi_sequence","wi_execution"},"reconciliations":{"plan_contract"},
            "model_update":{"wi_interfaces","wi_reviewed_joining","wi_independent"},
            "resume_receipt":{"wi_state","wi_sequence"}}
        for name,owners in permissions.items():
            if getattr(self,name) and self.owner_id not in owners: raise ValueError(f"{self.owner_id} cannot supply another owner's {name}")
        if self.search:
            if self.candidate and self.candidate!=self.search.checkpoint.incumbent: raise ValueError("Search and candidate disagree")
            if self.search.termination in {"cancelled","budget_limited"} and self.outcome!=self.search.termination:
                raise ValueError("Preserve the search owner's stopping outcome")
        return self


class CadStageOutcome(ContractModel):
    stage_id: Identifier
    bubble_name: Text
    outcome: Literal["succeeded","needs_information","not_checked","failed","cancelled","budget_limited","skipped","reused","prepared_input"]
    result: CadOwnerResult | None = None
    issues: tuple[WorkflowIssue, ...] = ()

    @model_validator(mode="after")
    def name(self) -> Self:
        if self.stage_id not in STAGES or self.bubble_name!=OWNER_NAMES[STAGES[self.stage_id].owner]:
            raise ValueError("Use exact mindmap bubble names for CAD outcomes")
        return self


class CadReport(CadRecord):
    parent_call: RecordReference
    context: ContractContext
    configuration: RecordReference
    configuration_document: CadConfiguration
    coordinator_version: Literal["wi-cad-entry-2"] = IMPLEMENTATION
    implementation_versions: tuple[VersionBinding, ...]
    phase: Literal["prepare","plan"]
    stages: tuple[CadStageOutcome, ...]
    findings: tuple[WorkflowIssue, ...]
    outcome: Literal["succeeded","needs_information","not_checked","failed","cancelled","budget_limited"]
    shared_context: tuple[RecordReference, ...]
    interpretation_key: InterpretationKey
    cache: InterpretationCache | None = None
    resume: CheckpointReference | None = None
    resume_consumed: StrictBool = False
    open_execution_requirements: tuple[Identifier, ...] = ()
    unresolved_planning_requirements: tuple[Identifier, ...] = ()
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def current(self) -> Self:
        if self.configuration!=self.configuration_document.as_reference() or self.interpretation_key.configuration!=self.configuration:
            raise ValueError("CAD report must retain its exact configuration document")
        for stage in self.stages:
            if stage.result: stage.result.context.assert_current(self.context)
        if self.resume: self.resume.context.assert_current(self.context)
        if self.resume_consumed and self.resume is None: raise ValueError("Consumed resume requires its exact checkpoint")
        return self


@dataclass(frozen=True)
class CadInvocation:
    call: CadStageCall
    source_bytes: Mapping[str, bytes]
    geometry: Mapping[str, object]
    control: RunControl
    previous: CadOwnerResult | None = None


@dataclass(frozen=True)
class CadOwnerResponse:
    result: CadOwnerResult
    geometry: Mapping[str, object] = field(default_factory=dict)


class CadAnswerDecision(CadRecord):
    owner_id: Identifier
    accepted: StrictBool
    reason: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    affected_stages: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    requirements: tuple[RequirementRecord, ...] = ()

    @model_validator(mode="after")
    def ownership(self) -> Self:
        if self.owner_id not in OWNER_NAMES or set(self.affected_stages)-STAGES.keys(): raise ValueError("Unknown CAD answer owner/stage")
        if any(r.owner_id!=self.owner_id for r in self.requirements): raise ValueError("Answer cannot rewrite another owner's requirements")
        return self


@dataclass(frozen=True)
class CadOwnerBinding:
    implementation_revision: str
    run: Callable[[CadInvocation], CadOwnerResponse]
    validate_cache: Callable[[InterpretationCache,CadStageCall],CacheVerdict] | None = None
    approve_reuse: Callable[[CadOwnerResult,CadStageCall],CadOwnerResponse | None] | None = None
    validate_resume: Callable[[CheckpointReference,CadStageCall],CheckpointReference | None] | None = None
    validate_answer: Callable[[InformationRequest,InformationAnswer,ContractContext],CadAnswerDecision] | None = None
    runtime_versions: tuple[VersionBinding, ...] = ()

    def __post_init__(self):
        versions=tuple(VersionBinding.model_validate(v) for v in self.runtime_versions)
        unique((v.component for v in versions),"owner runtime components")
        if not self.implementation_revision.strip() or not callable(self.run):
            raise ValueError("CAD owner binding needs an implementation revision and callable")
        object.__setattr__(self,"runtime_versions",versions)


@dataclass(frozen=True)
class CadServices:
    owners: Mapping[str,CadOwnerBinding] = field(default_factory=dict)
    caches: tuple[InterpretationCache, ...] = ()

    def __post_init__(self):
        if set(self.owners)-OWNER_NAMES.keys(): raise ValueError("Register CAD owners by their exact mindmap IDs")
        if any(not b.implementation_revision.strip() for b in self.owners.values()): raise ValueError("CAD owners need implementation revisions")
        caches=tuple(InterpretationCache.model_validate(c) for c in self.caches)
        unique((c.record_id for c in caches),"interpretation caches")
        object.__setattr__(self,"owners",MappingProxyType(dict(self.owners)))
        object.__setattr__(self,"caches",caches)


def _issue(code, owner, stage, message, blocking=True):
    return WorkflowIssue(code=code,owner_id=owner,stage=stage,message=message,blocking=blocking)


def _ready(result):
    return result is not None and result.outcome=="succeeded" and not result.questions and not result.context_needs and not any(i.blocking for i in result.findings)


def _product(results, name):
    return next((getattr(r,name) for r in reversed(tuple(results)) if getattr(r,name) is not None),None)


def _requirements(parent, results):
    records={r.requirement_id:r for r in parent}
    for result in results:
        for record in result.requirements:
            if record.requirement_id in records and record!=records[record.requirement_id]:
                raise ValueError("Changed requirement evidence/phase needs an owner-validated request revision")
            records[record.requirement_id]=record
    return tuple(records.values())


def _unresolved_planning(requirements, results):
    assessments={a.requirement:a for result in results for a in result.requirement_assessments}
    unresolved=[]
    for requirement in requirements:
        if requirement.applicability=="not_applicable": continue
        verdict=assessments.get(record_reference(requirement,requirement.requirement_id,requirement.revision))
        if (requirement.required_for=="unresolved" or requirement.applicability=="insufficient_information"
                or (requirement.required_for in {"planning","both"} and (
                    requirement.evidence_state in {"required","failed","unresolved","proposed"}
                    or verdict is None or verdict.owner_id!=requirement.owner_id or verdict.outcome!="satisfied"))):
            unresolved.append(requirement.requirement_id)
    return tuple(unresolved)


class AssemblyPlanningCoordinator:
    """Bind one CAD delegate to Work-instruction workflow; no second run entry."""
    def __init__(self, configuration: CadConfiguration | dict, services: CadServices | None = None):
        self.configuration=CadConfiguration.model_validate(configuration)
        self.services=services or CadServices()
        self._geometry: dict[str,object]={}

    def implementation_versions(self):
        return tuple(VersionBinding(component=owner,version=binding.implementation_revision+":"+hashlib.sha256(
            canonical_json_bytes([v.model_dump(mode="json") for v in binding.runtime_versions])).hexdigest())
            for owner,binding in sorted(self.services.owners.items()))

    def bind(self) -> OwnerBinding:
        identity=hashlib.sha256(canonical_json_bytes({"configuration":self.configuration.fingerprint(),
            "owners":[v.model_dump(mode="json") for v in self.implementation_versions()],"caches":[c.fingerprint() for c in self.services.caches]})).hexdigest()
        # Freeze this registration's configuration/services even if the caller
        # later configures a different delegate. Runtime geometry remains local.
        bound=AssemblyPlanningCoordinator(self.configuration,self.services)
        bound._geometry=self._geometry
        return OwnerBinding(f"{IMPLEMENTATION}:{identity}",bound.run,validate_answer=bound.validate_answer,validate_resume=bound.validate_resume)

    def run(self, invocation: Invocation) -> OwnerResponse:
        return _CadRun(self,invocation).execute()

    def clear_geometry(self) -> None:
        """Release this delegate's runtime handles; scene owners restore on demand."""
        self._geometry.clear()

    def validate_answer(self, question, answer, context):
        check_answer_binding(question,answer)
        if question.request!=context.request or set(question.source_bindings)!=set(context.sources):
            raise ValueError("CAD answer is stale for the current request/sources")
        binding=self.services.owners.get(question.requesting_owner)
        if binding is None or binding.validate_answer is None: raise ValueError("Original CAD question owner has no answer validator")
        decision=CadAnswerDecision.model_validate(binding.validate_answer(question,answer,context))
        if decision.owner_id!=question.requesting_owner: raise ValueError("CAD answer verdict changed its original owner")
        # The parent re-enters this delegate; the leaf's exact affected scope is
        # retained in its referenced decision/evidence, owned by that specialist.
        return AnswerDecision(owner_id=decision.owner_id,accepted=decision.accepted,reason=decision.reason,
            evidence=(*decision.evidence,decision.as_reference()),affected_owners=("wi_cad_entry",),requirements=decision.requirements)

    def validate_resume(self, checkpoint: CheckpointReference, parent: StageCall):
        stage={"wi_state":"state","wi_sequence":"search"}.get(checkpoint.owner_id)
        if stage is None or stage not in self.configuration.stages: raise ValueError("Checkpoint owner is outside the requested CAD scope")
        runner=_CadRun(self,Invocation(parent,MappingProxyType({s.source_id:Path(s.location).read_bytes()
            for s in parent.instruction.inputs.sources if s.availability=="available"}),RunControl()))
        runner.preflight()
        if runner.findings: raise ValueError("CAD resume preflight has unresolved inputs")
        approved=checkpoint
        # Search compatibility must pass through the adapter AND original owner.
        for owner_stage in (("search_request","search") if stage=="search" else ("state",)):
            binding=self.services.owners.get(STAGES[owner_stage].owner)
            if binding is None or binding.validate_resume is None: raise ValueError("Resume requires the adapter and original owner's compatibility checks")
            call=runner.call(owner_stage,operation="validate_resume",resume=approved)
            approved=binding.validate_resume(approved,call)
            if not isinstance(approved,CheckpointReference) or approved.checkpoint!=checkpoint.checkpoint or approved.owner_id!=checkpoint.owner_id:
                raise ValueError("CAD owner rejected or substituted the requested checkpoint")
            approved.context.assert_current(parent.context)
        return approved


class _CadRun:
    def __init__(self, coordinator: AssemblyPlanningCoordinator, invocation: Invocation):
        self.coordinator=coordinator
        self.config=coordinator.configuration
        self.services=coordinator.services
        self.invocation=invocation
        self.parent=invocation.call
        self.context=self.parent.context
        self.phase=self.parent.operation
        self.sources=dict(invocation.source_bytes)
        self.results: dict[str,CadOwnerResult]={}
        self.outcomes: list[CadStageOutcome]=[]
        self.findings: list[WorkflowIssue]=[]
        self.count=0
        self.session=uuid4().hex
        self.started=invocation.control.clock()
        self.event_count=0
        self.stopped=None
        self.resume=self.parent.resume
        self.resume_consumed=False
        self.cache=None
        self.previous=None
        self.geometry: dict[str,object]={}
        self.contexts=tuple(d for d in self.parent.dependencies if d.owner_id in CONTEXT_OWNERS)
        self.bom=next((d.bom for d in self.parent.dependencies if d.bom is not None),None)
        for dependency in reversed(self.parent.dependencies):
            if dependency.owner_id=="wi_cad_entry":
                for payload in dependency.payloads:
                    if payload.owner_schema==VERSION:
                        self.previous=CadReport.model_validate_json(payload.data_json)
                        break
            if self.previous: break
        if self.bom is None and self.previous:
            for dependency in reversed(self.parent.dependencies):
                for payload in dependency.payloads:
                    if payload.owner_schema=="work-instruction-bom-handoff/1":
                        self.bom=BomPreparation.model_validate_json(payload.data_json)
                        break
                if self.bom: break
        self.store=RunStore(self.parent.instruction.output.destination)
        self.manifest=None
        self.key=None

    def preflight(self):
        if self.parent.owner_id!="wi_cad_entry" or self.phase not in {"prepare","plan"}:
            raise ValueError("Assembly planning coordinator accepts the parent's prepare/plan CAD calls")
        if self.parent.instruction.mode_inputs.mode!="cad_bom": raise ValueError("CAD delegate requires explicit cad_bom mode")
        if self.context.request!=instruction_reference(self.parent.instruction): raise ValueError("CAD call is bound to another instruction revision")
        if self.config.as_reference() not in self.context.dependencies: raise ValueError("CAD configuration must be bound in workflow evidence")
        unique((c.owner_id for c in self.contexts),"shared context owners")
        for current in self.contexts: current.context.assert_current(self.context)
        for owner in ("module_61","wi_scene"):
            binding=self.services.owners.get(owner)
            if binding:
                supplied={v.component:v.version for v in binding.runtime_versions}
                if any(supplied.get(v.component)!=v.version for v in self.config.runtime_versions):
                    self.findings.append(_issue("runtime_version_mismatch",owner,"preflight","Source owner has not attested the requested interpreter/kernel/runtime versions"))
        snapshot=self.parent.settings
        subset=snapshot.for_consumer("wi_cad_entry")
        for dependency in self.context.settings:
            current=snapshot.for_consumer(dependency.consumer_id)
            if dependency.snapshot_sha256!=snapshot.fingerprint() or dependency.relevant_settings_sha256!=current.relevant_fingerprint():
                raise ValueError("CAD call mixes settings snapshots/subsets")
        if not any(s.consumer_id=="wi_cad_entry" for s in self.context.settings): raise ValueError("CAD context omits its settings binding")
        if subset.issues: self.findings.append(_issue("settings_unresolved","wi_cad_entry","preflight","CAD settings/evidence requirements are unresolved"))
        mode=self.parent.instruction.mode_inputs
        selected={mode.bom_source_id,*mode.cad_source_ids}
        source_records={s.source_id:s for s in self.parent.instruction.inputs.sources}
        bindings={s.source_id:s for s in self.context.sources}
        for identity in selected:
            source=source_records[identity]
            if (source.availability!="available" or identity not in self.sources or identity not in bindings
                    or source.content_sha256!=hashlib.sha256(self.sources.get(identity,b"")).hexdigest()
                    or bindings[identity].content_sha256!=source.content_sha256 or bindings[identity].revision!=source.revision):
                self.findings.append(_issue("source_integrity","wi_cad_entry","preflight",f"{identity}: selected source is unavailable or differs from its declared bytes/revision"))
        if self.bom is None: raise ValueError("CAD delegate requires the explicit prepared BOM handoff")
        original=source_records[mode.bom_source_id]
        if self.bom.source.source_id!=mode.bom_source_id or adapt_prepared_bom(json.loads(self.bom.original_json),original,self.parent.quantity_bases)!=self.bom:
            raise ValueError("Prepared BOM differs from the selected original source/quantity basis")
        self.findings.extend(self.bom.issues)
        interpreter=self.services.owners.get("module_61")
        self.key=InterpretationKey(sources=[bindings[s] for s in sorted(mode.cad_source_ids)],
            source_formats=[source_records[s].declared_format for s in sorted(mode.cad_source_ids)],
            interpreter_implementation=interpreter.implementation_revision if interpreter else "unavailable",
            runtime_versions=self.config.runtime_versions,configuration=self.config.as_reference(),policy_references=self.config.policy_references,
            relevant_settings_sha256=subset.relevant_fingerprint(),interpretation_schema=self.config.interpretation_schema)
        if self.previous:
            self.previous.context.assert_current(self.context)
            if (self.previous.configuration!=self.config.as_reference() or self.previous.interpretation_key!=self.key
                    or self.previous.implementation_versions!=self.coordinator.implementation_versions()):
                raise ValueError("Prepared CAD result has stale source/settings/runtime/configuration bindings")
            if self.resume is None: self.resume=self.previous.resume

    def event(self, stage, kind, *, attempt, outcome=None, related=(), checkpoint=None):
        self.event_count+=1
        values=dict(event_id=f"cad:{self.session}:{self.event_count}",run_id=self.parent.instruction.run_id,
            owner_id=STAGES[stage].owner,stage_id=f"cad:{stage}",attempt_id=attempt,timestamp=datetime.now(timezone.utc),
            clock_session_id=self.session,elapsed_ns=max(0,int((self.invocation.control.clock()-self.started)*1e9)),
            context=self.context,kind=kind,message=OWNER_NAMES[STAGES[stage].owner],related_records=(self.parent.as_reference(),*related))
        if outcome is not None: values["outcome"]=outcome
        if checkpoint is not None: values["checkpoint"]=checkpoint
        self.store.append_event(RunEvent(**values),expected_manifest=self.manifest.as_reference())

    def call(self, stage, *, operation=None, resume=None):
        spec=STAGES[stage]
        dependencies=tuple(self.results[s] for s in (*spec.needs,*spec.optional) if self.ready(s))
        return CadStageCall(record_id=f"cad-call:{self.session}:{self.count}:{stage}",revision=str(self.parent.instruction.attempt),
            parent_call=self.parent.as_reference(),instruction=self.parent.instruction,context=self.context,configuration=self.config,settings=self.parent.settings,
            stage_id=stage,owner_id=spec.owner,operation=operation or spec.phase,dependencies=dependencies,
            shared_context=self.contexts if spec.context else (),bom=self.bom,
            requirements=_requirements(self.parent.requirements,self.results.values()),declarations=self.parent.accepted_declarations,
            interpretation_key=self.key,resume=resume,planning_model=self.planning_model())

    def ready(self, stage):
        status=next((s for s in reversed(self.outcomes) if s.stage_id==stage),None)
        return (_ready(self.results.get(stage)) and status is not None
            and status.outcome in {"succeeded","reused","prepared_input"})

    def planning_model(self):
        for stage,result in reversed(tuple(self.results.items())):
            if not self.ready(stage): continue
            if result.model_update: return result.model_update.model
            if result.scene: return result.scene
        return None

    def readiness_issues(self, stage, result, resume=None):
        requirements=_requirements(self.parent.requirements,self.results.values())
        unresolved=set(_unresolved_planning(requirements,self.assessment_results()))
        issues=[_issue("planning_requirement_unresolved",r.owner_id,stage,
            f"{r.requirement_id}: current original-owner assessment is insufficient for the declared phase")
            for r in requirements if r.requirement_id in unresolved and r.due_stage in {stage,STAGES[stage].owner}]
        if resume and result.owner_id==resume.owner_id and (
                result.resume_receipt is None or result.resume_receipt.status!="consumed"):
            issues.append(_issue("resume_not_consumed",result.owner_id,stage,
                "Original state/search owner has not confirmed consumption of the approved checkpoint"))
        return tuple(issues)

    def assessment_results(self):
        # Current shared owners can supply their own readiness evidence before
        # CAD dispatch; specialist CAD results retain later, stage-bound verdicts.
        return (*[c for c in self.contexts if _ready(c) and c.context_ready],*self.results.values())

    def validate_model_update(self, update, call):
        base=call.planning_model
        model=update.model
        if base is None or update.base_model!=base.as_reference():
            raise ValueError("Planning model enrichment is not bound to the current model")
        if (model.record_id,model.revision)==(base.record_id,base.revision):
            raise ValueError("Planning model enrichment requires a new immutable record revision/identity")
        if (model.inputs,model.frames,model.authored_occurrences)!=(base.inputs,base.frames,base.authored_occurrences):
            raise ValueError("Planning model enrichment cannot change CAD sources, BOM, occurrences, mappings or frames")
        old_joints={joint.joint_id:joint for joint in base.joints}
        new_joints={joint.joint_id:joint for joint in model.joints}
        old_groups={group.group_id:group for group in base.groups}
        new_groups={group.group_id:group for group in model.groups}
        if not old_joints.keys()<=new_joints.keys() or not old_groups.keys()<=new_groups.keys():
            raise ValueError("Planning model enrichment cannot drop existing joints or groups")
        if call.owner_id=="wi_independent":
            if model.joints!=base.joints: raise ValueError("Independent subassembly planning cannot rewrite joining records")
            if any(new_groups[key].occurrence_ids!=group.occurrence_ids for key,group in old_groups.items()):
                raise ValueError("Changed group membership requires a new canonical group identity")
        else:
            if model.groups!=base.groups: raise ValueError("Connection/joining owners cannot rewrite assembly groups")
            if call.owner_id=="wi_interfaces":
                if any(new_joints[key]!=joint for key,joint in old_joints.items()):
                    raise ValueError("Connection query cannot rewrite existing joining records")
                if any(joint.specification is not None for key,joint in new_joints.items() if key not in old_joints):
                    raise ValueError("New connection hypotheses require the joining specification handoff before specification approval")
            elif call.owner_id=="wi_reviewed_joining":
                if new_joints.keys()!=old_joints.keys():
                    raise ValueError("Joining handoff must refer to joints established by connection evidence")
                if any((new_joints[key].occurrence_ids,new_joints[key].connection_evidence)!=(joint.occurrence_ids,joint.connection_evidence)
                        for key,joint in old_joints.items()):
                    raise ValueError("Joining handoff cannot substitute connection identities/evidence")

    def geometry_key(self, geometry):
        return hashlib.sha256(canonical_json_bytes({"geometry":geometry.fingerprint(),"context":self.context.fingerprint(),
            "configuration":self.config.fingerprint(),"owners":[v.model_dump(mode="json") for v in self.coordinator.implementation_versions()]})).hexdigest()

    def validate(self, response, call):
        if not isinstance(response,CadOwnerResponse): raise ValueError("CAD owner must return a typed CadOwnerResponse")
        r=CadOwnerResult.model_validate(response.result)
        if (r.owner_id,r.stage_id,r.call)!=(call.owner_id,call.stage_id,call.as_reference()):
            raise ValueError("CAD result belongs to another stage/owner/call fingerprint")
        r.context.assert_current(self.context)
        for q in r.questions:
            if q.settings is not None and q.settings!=record_reference(self.parent.settings,"effective-settings",self.parent.settings.schema_version):
                raise ValueError("CAD question uses stale effective settings")
        requirements=_requirements(call.requirements,(r,))
        expected={record_reference(item,item.requirement_id,item.revision):item for item in requirements}
        unique((a.requirement.fingerprint() for a in r.requirement_assessments),"requirement assessments")
        for verdict in r.requirement_assessments:
            if verdict.requirement not in expected or verdict.owner_id!=expected[verdict.requirement].owner_id:
                raise ValueError("Requirement assessment must identify the current requirement and its original owner")
        if r.model_update: self.validate_model_update(r.model_update,call)
        if r.resume_receipt:
            if call.resume is None or r.owner_id!=call.resume.owner_id or r.resume_receipt.checkpoint!=call.resume:
                raise ValueError("Resume receipt must confirm this exact owner-approved checkpoint and call")
        if r.interpretation and r.interpretation.owner_schema!=self.config.interpretation_schema:
            raise ValueError("Interpreter output schema does not match the declared version")
        if set(response.geometry)!={g.resource_id for g in r.geometry}:
            raise ValueError("Scene owner must supply runtime handles for exactly its declared geometry bindings")
        for g in r.geometry:
            if g.source not in self.key.sources or g.kernel_version!=next(v.version for v in self.config.runtime_versions if v.component=="kernel"):
                raise ValueError("Loaded geometry has stale CAD source/kernel bindings")
            if response.geometry[g.resource_id] is None: raise ValueError("Loaded geometry cannot be an empty runtime handle")
        if r.scene:
            if r.scene.authored_occurrences: raise ValueError("CAD scene cannot replace source occurrences with authored identities")
            if tuple(r.scene.inputs.bom_rows)!=tuple(self.bom.rows): raise ValueError("Scene changed or dropped prepared BOM rows/quantities")
            for occurrence in r.scene.inputs.occurrences:
                if not any(g.source.source_id==occurrence.source_id and g.geometry_reference==occurrence.geometry_reference for g in r.geometry):
                    raise ValueError("Scene occurrence has no loaded source-bound geometry")
            mappings=r.scene.inputs.mappings
            if _ready(r) and not r.scene.inputs.occurrences:
                raise ValueError("A ready CAD scene must contain physical source occurrences")
            if _ready(r) and any(m.status!="matched" for m in mappings):
                raise ValueError("Unresolved/conflicting CAD-BOM mappings cannot be labeled ready")
            if _ready(r) and self.bom.rows:
                if {m.occurrence_id for m in mappings if m.status=="matched"}!=r.scene.occurrence_ids():
                    raise ValueError("Ready scene lacks complete physical occurrence mappings")
                if {row for m in mappings for row in m.bom_row_ids}!={row.row_id for row in self.bom.rows}:
                    raise ValueError("Ready scene omits supplied BOM rows")
        cat=r.catalogue or _product(call.dependencies,"catalogue") or _product(self.results.values(),"catalogue")
        if r.catalogue and (call.planning_model is None or r.catalogue.model!=call.planning_model):
            raise ValueError("Catalogue substitutes a different planning model; use an original-owner model enrichment handoff")
        if r.state:
            if cat is None: raise ValueError("State requires its current catalogue")
            r.state.assert_catalogue(cat)
        candidate=r.candidate or (r.search.checkpoint.incumbent if r.search else None)
        if candidate:
            if cat is None: raise ValueError("Search candidate requires its canonical catalogue")
            candidate.assert_catalogue(cat)
            initial=_product(self.results.values(),"state")
            if initial is None or candidate.initial_state!=initial.as_reference(): raise ValueError("Search substituted a different initial planning state")
        if r.search and (cat is None or r.search.checkpoint.catalogue!=cat.as_reference()): raise ValueError("Search checkpoint has a stale catalogue")
        if r.search:
            initial=_product(self.results.values(),"state")
            if initial is None or r.search.checkpoint.initial_state!=initial.as_reference():
                raise ValueError("Search checkpoint has a stale initial planning state")
        if r.checkpoint and r.owner_id not in {"wi_state","wi_sequence"}: raise ValueError("Only state/search owners produce checkpoints")
        if r.checkpoint:
            expected="state" if r.owner_id=="wi_state" else "search"
            if r.checkpoint.kind!=expected: raise ValueError("Checkpoint kind differs from its owner")
            if r.search and r.checkpoint.checkpoint!=r.search.checkpoint.as_reference():
                raise ValueError("Search resume reference differs from the returned search checkpoint")
        if _ready(r):
            required={"interpretation":"interpretation","scene":"scene","catalogue_proposal":"catalogue","catalogue":"catalogue","state":"state","search":"search"}
            if call.stage_id in required and getattr(r,required[call.stage_id]) is None:
                raise ValueError(f"Successful {call.stage_id} omitted its required typed product")
            if call.stage_id not in required and call.stage_id!="reconciliation" and not r.payloads and not r.validation_bundles and not r.model_update:
                raise ValueError("Successful CAD stage requires its actual owner payload/evidence")
        return CadOwnerResponse(r,MappingProxyType(dict(response.geometry)))

    def _reconcile(self, invocation):
        from .requirement_questions import questions_for_reconciliations
        c=invocation.call
        outputs=tuple(reconcile_requirements(request) for result in c.dependencies for request in result.reconciliation_requests)
        issues=tuple(_issue("unresolved_evidence","plan_contract",c.stage_id,f"{requirement.owner_id}.{requirement.property}: {requirement.status}")
            for output in outputs for requirement in output.requirements if requirement.status!="resolved")
        return CadOwnerResponse(CadOwnerResult(record_id=f"reconciled:{c.record_id}",revision="1",stage_id=c.stage_id,owner_id=c.owner_id,
            call=c.as_reference(),context=c.context,outcome="needs_information" if issues else "succeeded",reconciliations=outputs,findings=issues,
            questions=questions_for_reconciliations(outputs,c.context,c.stage_id),
            payloads=[OwnerPayload(record_id=f"reconciliation-scope:{c.record_id}",revision="1",owner_schema="cad-reconciliation-scope/1",
                data_json=canonical_json_bytes({"requests":len(outputs),"completeness":"not_assessed"}).decode(),
                evidence=[d.as_reference() for d in c.dependencies])]))

    def cached(self, call, binding):
        if self.config.cache_policy=="disabled": return None
        matching=[cache for cache in self.services.caches if cache.key==self.key]
        if len(matching)>1: raise ValueError("Conflicting interpretation caches for the same source/policy key")
        if matching and binding.validate_cache:
            cache=matching[0]
            if cache.as_reference() not in self.context.dependencies: raise ValueError("Interpretation cache must be declared as workflow evidence")
            verdict=CacheVerdict.model_validate(binding.validate_cache(cache,call))
            if verdict.accepted:
                self.cache=cache
                return CadOwnerResponse(CadOwnerResult(record_id=f"cache:{call.record_id}",revision="1",stage_id=call.stage_id,owner_id=call.owner_id,
                    call=call.as_reference(),context=call.context,outcome="succeeded",interpretation=cache.payload,
                    payloads=[OwnerPayload(record_id=f"cache-verdict:{call.record_id}",revision="1",owner_schema="cad-cache-verdict/1",
                        data_json=canonical_json_bytes(verdict.model_dump(mode="json")).decode(),evidence=[verdict.owner_validation])]))
        if self.config.cache_policy=="require_current":
            return CadOwnerResponse(CadOwnerResult(record_id=f"cache-blocked:{call.record_id}",revision="1",stage_id=call.stage_id,owner_id=call.owner_id,
                call=call.as_reference(),context=call.context,outcome="needs_information",findings=[_issue("cache_incompatible","module_61",call.stage_id,
                    "A current source/interpreter/kernel/configuration-bound cache and original-owner validation are required")]))
        self.findings.append(_issue("cache_not_reused","module_61",call.stage_id,"No compatible owner-validated cache; explicit prefer_current policy permits fresh interpretation",False))
        return None

    def invoke(self, stage, *, old=None, restore=False):
        self.count+=1
        spec=STAGES[stage]
        attempt=f"cad:{self.session}:{self.count}"
        stop=self.stopped or self.invocation.control.stop_reason()
        if self.count>self.config.max_owner_calls: stop="budget_limited"
        if stop:
            self.stopped=stop
            self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[spec.owner],outcome=stop,
                issues=[_issue(stop,spec.owner,stage,"No further CAD owner work dispatched")]))
            return None
        binding=self.services.owners.get(spec.owner)
        if stage=="reconciliation" and binding is None: binding=CadOwnerBinding("assembly-requirements-1",self._reconcile)
        if binding is None:
            issue=_issue("owner_unavailable",spec.owner,stage,f"{OWNER_NAMES[spec.owner]} has no configured implementation")
            self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[spec.owner],outcome="not_checked",issues=[issue]))
            self.event(stage,"stage_finished",attempt=attempt,outcome="not_checked")
            return None
        resume=self.resume if self.resume and (spec.owner==self.resume.owner_id or (
            stage=="search_request" and self.resume.owner_id=="wi_sequence")) else None
        call=self.call(stage,operation="restore_geometry" if restore else None,resume=resume)
        self.event(stage,"stage_started",attempt=attempt,related=[call.as_reference()])
        try:
            if spec.owner in get_args(ConsumerId):
                declared=spec.owner in {c.consumer_id for c in self.parent.settings.request.consumers}
                if not declared or self.parent.settings.for_consumer(spec.owner).issues:
                    issue=_issue("settings_unresolved",spec.owner,stage,"Declare this owner's consumer settings and resolve required policy/evidence before dispatch")
                    self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[spec.owner],outcome="needs_information",issues=[issue]))
                    self.event(stage,"stage_finished",attempt=attempt,outcome="needs_information")
                    return None
            if resume:
                if binding.validate_resume is None: raise ValueError("Original state/search owner must validate resume against current prepared inputs")
                approved=binding.validate_resume(resume,call)
                if not isinstance(approved,CheckpointReference) or approved.checkpoint!=resume.checkpoint or approved.owner_id!=resume.owner_id:
                    raise ValueError("Resume owner rejected or changed the checkpoint")
                approved.context.assert_current(self.context)
                call=call.validated_replace(resume=approved)
                self.resume=approved
                self.event(stage,"progress",attempt=attempt,related=[call.as_reference(),approved.owner_validation])
            response=self.cached(call,binding) if stage=="interpretation" else None
            reused=response is not None and _ready(response.result)
            if response is None and old is not None and _ready(old) and binding.approve_reuse and not restore and not resume:
                response=binding.approve_reuse(old,call)
                reused=response is not None
            if response is None:
                response=binding.run(CadInvocation(call,MappingProxyType(self.sources),MappingProxyType(self.geometry),self.invocation.control,old))
            response=self.validate(response,call)
            result=response.result
            if restore and old and (result.scene!=old.scene or result.geometry!=old.geometry):
                raise ValueError("Restored source geometry differs from its prepared scene; reprepare explicitly")
            self.results[stage]=result
            for g in result.geometry:
                handle=response.geometry[g.resource_id]
                self.geometry[g.resource_id]=handle
                self.coordinator._geometry[self.geometry_key(g)]=handle
            issues=self.readiness_issues(stage,result,call.resume)
            status="needs_information" if issues and _ready(result) else "reused" if reused else result.outcome
            self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[spec.owner],outcome=status,result=result,issues=issues))
            self.event(stage,"stage_finished",attempt=attempt,
                outcome="needs_information" if issues and _ready(result) else result.outcome,related=[result.as_reference()])
            if result.checkpoint: self.event(stage,"checkpoint",attempt=attempt,checkpoint=result.checkpoint)
            if call.resume and spec.owner==call.resume.owner_id and result.resume_receipt:
                self.resume_consumed=result.resume_receipt.status=="consumed"
            if result.outcome in {"cancelled","budget_limited"}: self.stopped=result.outcome
            self.stopped=self.stopped or self.invocation.control.stop_reason()
            return result
        except (Exception,KeyboardInterrupt) as exc:
            outcome="cancelled" if isinstance(exc,KeyboardInterrupt) else "failed"
            if outcome=="cancelled": self.stopped=outcome
            issue=_issue("owner_contract_or_runtime_failure",spec.owner,stage,f"{type(exc).__name__}: {exc}")
            self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[spec.owner],outcome=outcome,issues=[issue]))
            report=self.store.read_report(self.parent.instruction.run_id)
            if not any(e.event.attempt_id==attempt and e.event.kind=="stage_finished" for e in report.events):
                self.event(stage,"stage_finished",attempt=attempt,outcome=outcome)
            return None

    def execute(self):
        self.preflight()
        journal=self.store.read_report(self.parent.instruction.run_id)
        journal.current_context.assert_current(self.context)
        if journal.manifest.effective_settings.record_sha256!=self.parent.settings.fingerprint(): raise ValueError("CAD reporting belongs to a different settings snapshot")
        self.manifest=journal.manifest
        old={s.stage_id:s.result for s in self.previous.stages if s.result} if self.previous else {}
        recorded={ref for e in journal.events if e.event.kind=="stage_finished" for ref in e.event.related_records}
        if any(result.as_reference() not in recorded for result in old.values()):
            raise ValueError("Prepared CAD result was not recorded by its producing owner in this run")
        prepared=(self.phase=="plan" and self.previous is not None and self.previous.phase=="prepare"
            and self.previous.outcome=="succeeded" and self.previous.shared_context==tuple(c.as_reference() for c in self.contexts))
        paused=False
        for stage,spec in STAGES.items():
            if stage not in self.config.stages or (self.phase=="prepare" and spec.phase=="plan"): continue
            if any(i.blocking for i in self.findings) or paused or self.stopped:
                self.skip(stage,"Earlier CAD preflight/context/limit prevents this stage")
                continue
            if any(not self.ready(s) for s in spec.needs):
                self.skip(stage,"Required CAD handoff is unavailable or blocked")
                continue
            if prepared and spec.phase=="prepare" and stage in old and _ready(old[stage]):
                result=old[stage]
                missing=[g for g in result.geometry if self.geometry_key(g) not in self.coordinator._geometry]
                if missing:
                    result=self.invoke(stage,old=result,restore=True)
                else:
                    self.results[stage]=result
                    self.geometry.update({g.resource_id:self.coordinator._geometry[self.geometry_key(g)] for g in result.geometry})
                    issues=self.readiness_issues(stage,result)
                    self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[spec.owner],
                        outcome="needs_information" if issues else "prepared_input",result=result,issues=issues))
            else:
                result=self.invoke(stage,old=old.get(stage))
            if result and result.context_needs: paused=True
        return self.finish()

    def skip(self,stage,message):
        self.outcomes.append(CadStageOutcome(stage_id=stage,bubble_name=OWNER_NAMES[STAGES[stage].owner],outcome="skipped",
            issues=[_issue("dependency_not_ready",STAGES[stage].owner,stage,message,False)]))
        self.event(stage,"stage_finished",attempt=f"cad:{self.session}:skipped:{stage}",outcome="skipped")

    def finish(self):
        results=tuple(self.results.values())
        findings=tuple(self.findings)+tuple(i for stage in self.outcomes for i in (*stage.issues,*(stage.result.findings if stage.result else ())))
        questions=tuple(q for result in results for q in result.questions)
        needs=tuple(n for result in results for n in result.context_needs)
        requirements=_requirements(self.parent.requirements,results)
        unresolved=_unresolved_planning(requirements,self.assessment_results())
        due={s for s in self.config.stages if STAGES[s].phase==self.phase}|{STAGES[s].owner for s in self.config.stages if STAGES[s].phase==self.phase}
        phase_blocked=any(r.requirement_id in unresolved and (self.phase=="plan" or r.due_stage in due) for r in requirements)
        execution=tuple(r.requirement_id for r in requirements if r.applicability!="not_applicable" and r.required_for in {"execution","both"})
        failed=any(s.outcome=="failed" for s in self.outcomes)
        incomplete=any(s.outcome not in {"succeeded","reused","prepared_input"} for s in self.outcomes)
        outcome=self.stopped or ("failed" if failed else "needs_information" if incomplete or phase_blocked or questions or needs or any(i.blocking for i in findings) else "succeeded")
        if self.resume and self.phase=="plan" and not self.resume_consumed:
            findings+=(_issue("resume_not_consumed","wi_cad_entry","resume","Original state/search owner did not execute the approved resume"),)
            if outcome=="succeeded": outcome="needs_information"
        report=CadReport(record_id=f"cad-report:{self.parent.record_id}",revision=self.parent.revision,parent_call=self.parent.as_reference(),
            context=self.context,configuration=self.config.as_reference(),configuration_document=self.config,
            implementation_versions=self.coordinator.implementation_versions(),phase=self.phase,
            stages=self.outcomes,findings=findings,outcome=outcome,shared_context=[c.as_reference() for c in self.contexts],interpretation_key=self.key,
            cache=self.cache,resume=self.resume,resume_consumed=self.resume_consumed,open_execution_requirements=execution,unresolved_planning_requirements=unresolved)
        payloads=[OwnerPayload(record_id=report.record_id,revision=report.revision,owner_schema=VERSION,
            data_json=canonical_json_bytes(report.model_dump(mode="json")).decode(),evidence=[self.parent.as_reference(),self.config.as_reference()]),
            OwnerPayload(record_id=f"bom:{report.record_id}",revision=report.revision,owner_schema="work-instruction-bom-handoff/1",
                data_json=canonical_json_bytes(self.bom.model_dump(mode="json")).decode(),evidence=[record_reference(self.bom,"prepared-bom")])]
        search=_product(results,"search")
        candidate=search.checkpoint.incumbent if search else _product(results,"candidate")
        # CAD stage scope is not whole-plan coverage or final instruction approval.
        result=OwnerResult(record_id=report.record_id,revision=report.revision,owner_id="wi_cad_entry",operation=self.phase,
            call=self.parent.as_reference(),context=self.context,outcome=outcome,findings=findings,questions=questions,context_needs=needs,
            requirements=requirements,requirement_assessments=[a for r in results for a in r.requirement_assessments],payloads=payloads,
            catalogue=_product(results,"catalogue"),candidate=candidate,search=search,validation_bundles=[b for r in results for b in r.validation_bundles],
            checkpoint=_product(results,"checkpoint"),
            consumed_resume=self.parent.resume if self.resume_consumed else None)
        return OwnerResponse(result)


def bind_interpreter(parser: Callable[[Path],dict], *, implementation_revision: str,
                     runtime_versions: tuple[VersionBinding, ...]) -> CadOwnerBinding:
    """Bridge an explicitly configured upstream interpreter; import it lazily.

    No geometry/kernel algorithm is copied. Unsupported formats/runtime failures
    remain source-owner failures; this bridge does not silently switch adapters.
    """
    def run(invocation):
        c=invocation.call
        observed=[]
        for source in c.interpretation_key.sources:
            with TemporaryDirectory(prefix="wi-cad-") as folder:
                index=c.interpretation_key.sources.index(source)
                extension=c.interpretation_key.source_formats[index].lower().lstrip(".")
                if extension not in {"step","stp"}: raise ValueError("This upstream interpreter bridge supports explicit STEP/STP only")
                path=Path(folder)/f"source-{index}.{extension}"
                path.write_bytes(invocation.source_bytes[source.source_id])
                result=parser(path)
            if not isinstance(result,dict) or result.get("source",{}).get("sha256")!=source.content_sha256:
                raise ValueError("Interpreter observation does not identify the captured CAD content")
            if result.get("schema_version")!=c.configuration.interpretation_schema:
                raise ValueError("Interpreter returned an unexpected observation schema")
            observed.append(dict(source=source.model_dump(mode="json"),observation=result))
        payload=OwnerPayload(record_id=f"interpretation:{c.record_id}",revision="1",owner_schema=c.configuration.interpretation_schema,
            data_json=canonical_json_bytes({"observations":observed}).decode(),evidence=[c.configuration.as_reference()])
        return CadOwnerResponse(CadOwnerResult(record_id=f"interpreted:{c.record_id}",revision="1",stage_id=c.stage_id,owner_id=c.owner_id,
            call=c.as_reference(),context=c.context,outcome="succeeded",interpretation=payload))
    return CadOwnerBinding(implementation_revision,run,runtime_versions=runtime_versions)


CadStageCall.model_rebuild()
