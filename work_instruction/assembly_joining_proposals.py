"""Joining method proposals: unconfirmed drafts from current connection/BOM evidence.

Reuses the fastener owner's pure text-role rules; never repeats CAD recognition,
allocates hardware, validates a specification or selects process settings.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Annotated, Callable, Literal, Self

from pydantic import Field, model_validator

import cad_fastener_recognition as fastener_owner
import cad_fastener_locations as location_owner
import cad_mating_analysis as mating_owner
from . import assembly_interfaces as connections_owner, assembly_scene_adapter as scene_owner, cad_bom_matcher as matcher, cad_entry, plan
from .assembly_contracts import BomRow, ContractContext, RecordReference, VersionedRecord
from .contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique
from .planning_settings import SettingsSnapshot

BUBBLE_NAME = "Joining method proposals"
OWNER_ID = "wi_proposals"
IMPLEMENTATION_REVISION = "wi-joining-method-proposals-1"
PRIMARY_ROLES = frozenset(("bolt","screw","nut"))
INTERFACE_RELATIONS = frozenset(("opposed_planar_candidate","opposed_coaxial_candidate","boundary_proximity"))


def _encoded(value):
    if isinstance(value,ContractModel): value=value.model_dump(mode="json")
    return canonical_json_bytes(value).decode("utf-8")


def _id(prefix,*values):
    return prefix+sha256(canonical_json_bytes([v.model_dump(mode="json") if isinstance(v,ContractModel) else v for v in values])).hexdigest()


class JoiningRecord(VersionedRecord):
    schema_version: Literal["joining-method-proposals/1"] = "joining-method-proposals/1"


class ProposalEngine(ContractModel):
    owner_sha256: Sha256
    connection_owner_sha256: Sha256
    fastener_role_sha256: Sha256


def engine_stamp() -> ProposalEngine:
    return ProposalEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        connection_owner_sha256=connections_owner.owner_stamp(),fastener_role_sha256=fastener_owner.owner_stamp())


class JoiningRequest(JoiningRecord):
    context: ContractContext
    connections: connections_owner.ConnectionResult
    bom: plan.BomPreparation
    settings: SettingsSnapshot
    engine: ProposalEngine
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def bindings(self) -> Self:
        connections_owner._same_context_inputs(self.connections.request.context,self.context)
        if self.bom!=self.connections.request.scene.request.matching.request.bom:
            raise ValueError("Joining proposals require the exact current scene-matched BOM/quantity basis")
        if self.settings!=self.connections.request.settings: raise ValueError("Joining proposals substituted the effective settings snapshot")
        if self.engine.connection_owner_sha256!=self.connections.request.owner_sha256:
            raise ValueError("Joining request uses an incompatible connection-query implementation")
        refs={r.record_id:r for r in self.context.dependencies}
        parents=(self.connections,self.connections.request.scene)
        for parent in parents:
            if parent.record_id in refs and refs[parent.record_id]!=parent.as_reference(): raise ValueError("Current joining parent reference is stale")
        if len(self.connections.answers)+len(self.bom.rows)>self.max_records: raise ValueError("Joining proposal input record budget exceeded")
        return self


class BomRoleEvidence(JoiningRecord):
    occurrence_id: Identifier
    original_match: matcher.OccurrenceMatch
    original_rows: tuple[BomRow, ...]
    categories: tuple[fastener_owner.Category, ...]
    status: Literal["text_hypothesis","no_category","no_description","association_unresolved","no_bom_association"]
    evidence: Annotated[tuple[RecordReference, ...],Field(min_length=1)]
    classifier_owner: Literal["4. Fastener identification"] = "4. Fastener identification"
    classifier_sha256: Sha256
    authority: Literal["matched_description_text_hypothesis_not_recognized_hardware"] = "matched_description_text_hypothesis_not_recognized_hardware"


class RoleAssessment(ContractModel):
    original: fastener_owner.IdentityEvidence
    supported_categories: tuple[fastener_owner.Category, ...]
    disposition: Literal["usable_hypothesis","retained_only","unresolved"]
    reason: Text


class HardwareProposal(JoiningRecord):
    occurrence_id: Identifier
    definition_id: Identifier | None
    identification: fastener_owner.OccurrenceFasteners | None
    locations: tuple[location_owner.FastenerLocation, ...]
    bom_role: BomRoleEvidence
    role_evidence: tuple[RoleAssessment, ...]
    candidate_categories: tuple[fastener_owner.Category, ...]
    eligible_categories: tuple[fastener_owner.Category, ...]
    configuration_state: Literal["active","suppressed","unresolved"]
    issues: tuple[Text, ...]
    allocation: Literal["unresolved"] = "unresolved"
    authority: Literal["physical_occurrence_candidate_not_hardware_approval"] = "physical_occurrence_candidate_not_hardware_approval"


class MethodHypothesis(JoiningRecord):
    method: Literal["mechanical_fastening","cylindrical_fit"]
    occurrence_ids: Annotated[tuple[Identifier, ...],Field(min_length=2)]
    hardware_occurrence_ids: tuple[Identifier, ...]
    evidence: Annotated[tuple[RecordReference, ...],Field(min_length=1)]
    rationale: Text
    unresolved_specifications: Annotated[tuple[Text, ...],Field(min_length=1)]
    status: Literal["unconfirmed"] = "unconfirmed"
    authority: Literal["candidate_method_not_validated_specification_or_feasibility"] = "candidate_method_not_validated_specification_or_feasibility"


class JoiningProposal(JoiningRecord):
    pair_occurrence_ids: Annotated[tuple[Identifier, ...],Field(min_length=2,max_length=2)]
    query_ids: Annotated[tuple[Identifier, ...],Field(min_length=1)]
    original_answers: Annotated[tuple[connections_owner.ConnectionAnswer, ...],Field(min_length=1)]
    status: Literal["draft_hypotheses","unresolved","not_evaluated"]
    hypotheses: tuple[MethodHypothesis, ...]
    hardware: tuple[HardwareProposal, ...]
    bom_roles: tuple[BomRoleEvidence, ...]
    native_memberships: tuple[connections_owner.NativeMatch, ...]
    reviewed_overlays: tuple[connections_owner.ReviewedJoiningOverlay, ...]
    unresolved_specifications: Annotated[tuple[Text, ...],Field(min_length=1)]
    issues: tuple[Text, ...]
    selected_method: None = None
    engineering_validated: Literal[False] = False


class HardwareClaim(ContractModel):
    occurrence_id: Identifier
    proposal_ids: Annotated[tuple[Identifier, ...],Field(min_length=1)]
    status: Literal["unallocated_candidate","shared_candidate_requires_allocation"]
    authority: Literal["candidate_presence_across_draft_scopes_not_exclusive_ownership"] = "candidate_presence_across_draft_scopes_not_exclusive_ownership"


class ProposalCoverage(ContractModel):
    source_queries: PositiveInteger
    source_evaluated_queries: NonnegativeInteger
    source_unvisited_query_ids: tuple[Identifier, ...]
    draft_groups: NonnegativeInteger
    groups_with_hypotheses: NonnegativeInteger
    unresolved_groups: NonnegativeInteger
    not_evaluated_groups: NonnegativeInteger
    retained_occurrences: NonnegativeInteger
    candidate_hardware_occurrences: NonnegativeInteger
    unmatched_bom_row_ids: tuple[Identifier, ...]
    unresolved_mapping_occurrence_ids: tuple[Identifier, ...]
    parent_query_coverage: connections_owner.QueryCoverage
    complete_assembly_joining: Literal[False] = False


QUESTIONS = (
    "A joining specification has not been validated for these exact connection/source revisions",
    "Retained members, engagement and any applicable hardware allocation require owner validation",
    "Required engineering calculations, process settings and tooling/access validation remain with their owners",
)


def _bom_role(request,occurrence_id,request_ref,matching_ref):
    matching=request.connections.request.scene.request.matching
    match=next(m for m in matching.matching.occurrences if m.occurrence_id==occurrence_id)
    rows={r.row_id:r for r in request.bom.rows}
    row_ids=(match.bom_row_id,) if match.status=="matched" else tuple(dict.fromkeys((*match.candidate_row_ids,*match.declared_row_ids)))
    originals=tuple(rows[i] for i in row_ids if i in rows)
    categories=()
    if match.status!="matched": status="association_unresolved" if originals else "no_bom_association"
    elif not originals[0].description: status="no_description"
    else:
        # Reuse this owner service's vocabulary, nonhardware-context exclusions
        # and local-negation rules. This is explicit lexical evidence projection,
        # not CAD recognition, a second classifier or hardware verification.
        categories=fastener_owner._text_categories(originals[0].description)
        status="text_hypothesis" if categories else "no_category"
    return BomRoleEvidence(record_id=_id("joining-bom-role-",request_ref,occurrence_id),revision=request.revision,occurrence_id=occurrence_id,
        original_match=match,original_rows=originals,categories=categories,status=status,
        evidence=(matching_ref,matcher.bom_reference(request.bom),*match.evidence),classifier_sha256=request.engine.fastener_role_sha256)


def _roles(request,identity,bom_role):
    if identity is None: return ()
    rows={r.row_id:r for r in bom_role.original_rows}
    output=[]
    for evidence in identity.evidence:
        categories=tuple(sorted({candidate.category for candidate in identity.candidates if evidence.evidence_id in candidate.evidence_ids and candidate.category in evidence.categories}))
        usable=evidence.strength in {"source_declared","text_hypothesis"} and evidence.basis in {"cad_metadata","semantic_pmi","bom_description"}
        reason="Original evidence retained without a qualified supported role; labels, annotations and measured compatibility cannot promote hardware identity"
        disposition="retained_only"
        if evidence.basis=="bom_description":
            locator="BOM row: "
            row=rows.get(evidence.locator[len(locator):]) if evidence.locator.startswith(locator) else None
            current=(bom_role.original_match.status=="matched" and evidence.association_status=="matched" and row is not None and
                row.row_id==bom_role.original_match.bom_row_id and evidence.value==row.description and evidence.source==request.bom.source and
                evidence.source_record==request.connections.request.scene.request.catalog.as_reference())
            if not current:
                usable=False;disposition="unresolved";reason="Catalogue BOM role differs from the current matched row/source/description/occurrence association"
        if usable and categories:
            disposition="usable_hypothesis";reason="Original source declaration or current matched text supports an unconfirmed role hypothesis only"
        output.append(RoleAssessment(original=evidence,supported_categories=categories if usable else (),disposition=disposition,reason=reason))
    return tuple(output)


def _hardware(request,occurrence,identity,locations,bom_role,request_ref):
    roles=_roles(request,identity,bom_role)
    candidates=set(bom_role.categories)
    if identity: candidates.update(c.category for c in identity.candidates)
    eligible=set(bom_role.categories)
    eligible.update(c for r in roles for c in r.supported_categories)
    issues=[]
    if identity:
        issues.extend((*identity.ambiguities,*identity.issues))
        if identity.specification_alternatives: issues.append("Original specification alternatives remain unreconciled")
        if identity.metadata_discrepancy_ids: issues.append("Original hardware metadata discrepancies remain unresolved")
    if any(r.disposition=="unresolved" for r in roles): issues.append("Some retained catalogue role evidence is not supported by the current BOM association")
    if len(candidates)>1: issues.append("Competing hardware/category hypotheses retained without choosing a source winner")
    if occurrence.effective_configuration_state!="active":
        eligible.clear();issues.append("Suppressed/configuration-unresolved occurrence cannot support an active joining-method hypothesis")
    if not eligible: issues.append("No qualified source-role or currently matched BOM text hypothesis")
    return HardwareProposal(record_id=_id("joining-hardware-",request_ref,occurrence.occurrence_id),revision=request.revision,
        occurrence_id=occurrence.occurrence_id,definition_id=occurrence.definition_id,identification=identity,locations=locations,bom_role=bom_role,
        role_evidence=roles,candidate_categories=tuple(sorted(candidates)),eligible_categories=tuple(sorted(eligible)),
        configuration_state=occurrence.effective_configuration_state,issues=tuple(dict.fromkeys(issues)))


def _relevant(record):
    return bool(set(record.observation.relations)&INTERFACE_RELATIONS)


def _derive(request):
    source=request.connections
    request_ref=request.as_reference();source_ref=source.as_reference()
    scene=source.request.scene
    matching=scene.request.matching;matching_ref=matching.as_reference()
    occurrences={o.original.occurrence_id:o.original for o in scene.occurrences}
    # All geometries remain existing owner observations, including candidate
    # hardware-to-each-member edges behind a third-party association record.
    mating,_,_=connections_owner._owners(source.request)
    geometry={g.as_reference():g for g in mating.mating.geometric_connections} if mating else {}
    grouped={}
    for answer in source.answers:
        pair=tuple(sorted((answer.query.occurrence_a,answer.query.occurrence_b)))
        grouped.setdefault(pair,[]).append(answer)
    proposals=[];claims={};emitted=0
    for pair,answers_list in sorted(grouped.items()):
        answers=tuple(answers_list);group_id=_id("joining-draft-",request_ref,list(pair))
        evaluated=tuple(a for a in answers if a.status=="answered")
        native={};overlays={};identities={};locations={};associated={};direct={};issues=[]
        for answer in evaluated:
            for g in answer.geometric_connections: direct[g.as_reference()]=g
            for item in answer.native_connections: native[(item.original.as_reference(),item.relevance)]=item
            for item in answer.joining_overlays: overlays[item.as_reference()]=item
            for item in answer.endpoint_fasteners: identities[item.occurrence_id]=item
            for item in (*answer.endpoint_locations,*answer.associated_fasteners):
                identities[item.occurrence_id]=item.identification
                locations.setdefault(item.occurrence_id,{})[item.as_reference()]=item
            for item in answer.associated_fasteners: associated.setdefault(item.occurrence_id,{})[item.as_reference()]=item
            issues.extend(answer.issues)
        if len(evaluated)!=len(answers): issues.append("Some source connection queries were not evaluated; checked work has not been extended")
        population=tuple(sorted(set(pair)|set(associated))) if evaluated else ()
        bom_roles={key:_bom_role(request,key,request_ref,matching_ref) for key in population}
        hardware=[]
        for key in population:
            identity=identities.get(key)
            item=_hardware(request,occurrences[key],identity,tuple(locations.get(key,{}).values()),bom_roles[key],request_ref)
            if item.candidate_categories or (identity and (identity.status in {"candidate","ambiguous"} or identity.specification_alternatives)):
                hardware.append(item)
        hypotheses=[]
        direct_candidates=tuple(g for g in direct.values() if _relevant(g))
        for item in hardware:
            if not set(item.eligible_categories)&PRIMARY_ROLES: continue
            support=[]
            if item.occurrence_id in pair:
                support=list(direct_candidates)
            else:
                for location in associated.get(item.occurrence_id,{}).values():
                    edges={}
                    for member in pair:
                        counter=next((c for c in location.counterparts if c.occurrence_id==member),None)
                        edges[member]=tuple(geometry[r] for r in counter.geometric_connections if r in geometry and
                            set(geometry[r].occurrence_ids)=={item.occurrence_id,member} and _relevant(geometry[r])) if counter else ()
                    if all(edges.values()): support.extend(g for values in edges.values() for g in values)
            support={g.as_reference():g for g in support}
            if not support:
                issues.append(item.occurrence_id+": role evidence lacks relevant current geometry to the requested members")
                continue
            participants=tuple(sorted(set(pair)|{item.occurrence_id}))
            hypotheses.append(MethodHypothesis(record_id=_id("joining-method-",group_id,"mechanical_fastening",item.occurrence_id),revision=request.revision,
                method="mechanical_fastening",occurrence_ids=participants,hardware_occurrence_ids=(item.occurrence_id,),
                evidence=(item.as_reference(),*support),rationale="Qualified source/current matched text suggests bolt, screw or nut hardware with existing relevant interface candidates; method, engagement and retention remain unconfirmed",
                unresolved_specifications=QUESTIONS))
        fits=tuple(g for g in direct.values() if "opposed_coaxial_candidate" in g.observation.relations)
        if fits:
            hypotheses.append(MethodHypothesis(record_id=_id("joining-method-",group_id,"cylindrical_fit"),revision=request.revision,method="cylindrical_fit",
                occurrence_ids=pair,hardware_occurrence_ids=(),evidence=tuple(g.as_reference() for g in fits),
                rationale="Existing opposed coaxial surface candidates support a generic cylindrical-fit hypothesis only; fit class, interference, retention and assembly method are unknown",
                unresolved_specifications=QUESTIONS))
        if native: issues.append("Native multipart/partial declarations remain source membership constraints, not manufacturing methods or complete joint stacks")
        if overlays: issues.append("Separately reviewed declarations remain original evidence; their review is not transferred to generated hypotheses")
        if not hypotheses: issues.append("No supported joining method hypothesis from the supplied checked evidence; no weld, adhesive, thread, torque or fit class is invented")
        for comparison in matching.matching.property_comparisons:
            if comparison.occurrence_id in population and comparison.status in {"conflict","unresolved"}:
                issues.append(comparison.occurrence_id+": original CAD/BOM property comparison remains "+comparison.status)
        if any(b.original_match.status!="matched" for b in bom_roles.values()): issues.append("Unmatched/ambiguous/conflicting BOM associations remain unresolved")
        proposal=JoiningProposal(record_id=group_id,revision=request.revision,pair_occurrence_ids=pair,query_ids=tuple(a.query.query_id for a in answers),original_answers=answers,
            status="not_evaluated" if not evaluated else "draft_hypotheses" if hypotheses else "unresolved",hypotheses=tuple(hypotheses),hardware=tuple(hardware),bom_roles=tuple(bom_roles.values()),
            native_memberships=tuple(native.values()),reviewed_overlays=tuple(overlays.values()),unresolved_specifications=QUESTIONS,issues=tuple(dict.fromkeys(issues)))
        proposals.append(proposal)
        for item in hardware: claims.setdefault(item.occurrence_id,[]).append(group_id)
        emitted+=1+len(hardware)+len(hypotheses)+len(native)+len(overlays)+len(bom_roles)
        if emitted>request.max_records: raise ValueError("Joining result record budget exceeded; no silent truncation")
    hardware_claims=tuple(HardwareClaim(occurrence_id=key,proposal_ids=tuple(values),status="shared_candidate_requires_allocation" if len(values)>1 else "unallocated_candidate") for key,values in sorted(claims.items()))
    coverage=ProposalCoverage(source_queries=len(source.answers),source_evaluated_queries=source.coverage.evaluated_queries,
        source_unvisited_query_ids=source.coverage.unvisited_query_ids,draft_groups=len(proposals),groups_with_hypotheses=sum(p.status=="draft_hypotheses" for p in proposals),
        unresolved_groups=sum(p.status=="unresolved" for p in proposals),not_evaluated_groups=sum(p.status=="not_evaluated" for p in proposals),
        retained_occurrences=len(occurrences),candidate_hardware_occurrences=len(hardware_claims),unmatched_bom_row_ids=matching.matching.unmatched_bom_row_ids,
        unresolved_mapping_occurrence_ids=tuple(m.occurrence_id for m in matching.matching.occurrences if m.status!="matched"),parent_query_coverage=source.coverage)
    return tuple(proposals),hardware_claims,coverage


LIMITATIONS=(
    "Joining hypotheses are drafts only. No selected method, validated specification, confirmed joint, hardware allocation, state transition or engineering/release approval is produced.",
    "BOM text reuses the fastener owner's lexical rules only for current matched occurrences; source evidence is not recognized hardware, a nominal specification or permission to invent occurrences from quantity.",
    "Mechanical-fastening hypotheses require qualified bolt/screw/nut role evidence and relevant existing geometry. Washer/pin/other-hardware and geometry/weak labels alone do not establish threading.",
    "Opposed coaxial observations support generic cylindrical-fit hypotheses only, not a fit class, interference, engagement, retention or manufacturing feasibility.",
    "Native multipart memberships, third-party associations, contact graphs, source conflicts and separately reviewed declarations remain distinct evidence. Duplicate/reversed queries are one pair scope; different scopes retain shared-hardware uncertainty.",
    "Specification questions are pending owner validation, not this program's exhaustive mandatory specification rules. Calculations, tooling/access, retained members, joining validation and instructions remain with their owners.",
    "Source query budgets/unchecked work and whole-assembly incompleteness are preserved. No CAD import, recognition or new geometric discovery occurs here.",
)


class JoiningResult(JoiningRecord):
    implementation_revision: Literal["wi-joining-method-proposals-1"] = IMPLEMENTATION_REVISION
    request: JoiningRequest
    proposals: tuple[JoiningProposal, ...]
    hardware_claims: tuple[HardwareClaim, ...]
    coverage: ProposalCoverage
    unassigned_native: tuple[mating_owner.DeclaredConnection, ...]
    limitations: tuple[Text, ...] = LIMITATIONS
    authority: Literal["unconfirmed_joining_drafts_not_accepted_plan"] = "unconfirmed_joining_drafts_not_accepted_plan"

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id!=self.request.record_id+":proposals" or self.revision!=self.request.revision: raise ValueError("Joining result identity differs from request")
        if (self.proposals,self.hardware_claims,self.coverage)!=_derive(self.request) or self.unassigned_native!=self.request.connections.unassigned_native or self.limitations!=LIMITATIONS:
            raise ValueError("Joining snapshot differs from source evidence, associations, hypotheses or coverage")
        return self


def propose_joining(request: JoiningRequest) -> JoiningResult:
    request=JoiningRequest.model_validate(request)
    if request.engine!=engine_stamp(): raise ValueError("Joining/connection/role-classifier implementation is stale")
    proposals,claims,coverage=_derive(request)
    return JoiningResult(record_id=request.record_id+":proposals",revision=request.revision,request=request,proposals=proposals,hardware_claims=claims,
        coverage=coverage,unassigned_native=request.connections.unassigned_native)


def reload_joining(serialized: str | bytes,current_request: JoiningRequest) -> JoiningResult:
    result=JoiningResult.model_validate_json(serialized)
    if result.request.as_reference()!=current_request.as_reference(): raise ValueError("Stale joining sources/connection/BOM/settings snapshot")
    rebuilt=propose_joining(current_request)
    if result.as_reference()!=rebuilt.as_reference(): raise ValueError("Joining result differs from current evidence projection")
    return rebuilt


Consumer = Literal["Joining specification validator","Joining engineering calculations","Joining tooling requirements","Base planning input handoff","Base-to-prerequisite handoff"]


class JoiningDraftHandoff(JoiningRecord):
    consumer: Consumer
    result: RecordReference
    context: ContractContext
    connections: RecordReference
    prepared_bom: RecordReference
    proposals: tuple[JoiningProposal, ...]
    hardware_claims: tuple[HardwareClaim, ...]
    coverage: ProposalCoverage
    unassigned_native: tuple[mating_owner.DeclaredConnection, ...]
    limitations: tuple[Text, ...]
    authority: Literal["draft_input_with_unresolved_specifications_only"] = "draft_input_with_unresolved_specifications_only"


def joining_handoff(result: JoiningResult,current_request: JoiningRequest,consumer: Consumer) -> JoiningDraftHandoff:
    result=reload_joining(result.model_dump_json(),current_request)
    return JoiningDraftHandoff(record_id=result.record_id+":handoff:"+consumer,revision=result.revision,consumer=consumer,result=result.as_reference(),context=current_request.context,
        connections=current_request.connections.as_reference(),prepared_bom=matcher.bom_reference(current_request.bom),proposals=result.proposals,
        hardware_claims=result.hardware_claims,coverage=result.coverage,unassigned_native=result.unassigned_native,limitations=result.limitations)


def owner_payload(result: JoiningResult,current_request: JoiningRequest) -> plan.OwnerPayload:
    result=reload_joining(result.model_dump_json(),current_request)
    return plan.OwnerPayload(record_id=result.record_id+":payload",revision=result.revision,owner_schema=result.schema_version,data_json=_encoded(result),
        evidence=(result.as_reference(),current_request.connections.as_reference(),matcher.bom_reference(current_request.bom)))


def bind_joining_proposals(provider: Callable[[cad_entry.CadInvocation],JoiningRequest]) -> cad_entry.CadOwnerBinding:
    def run(invocation):
        call=invocation.call
        if (call.owner_id,call.stage_id,call.operation)!=(OWNER_ID,"joining_proposals","prepare"):
            raise ValueError("Joining method proposals owns only joining_proposals preparation")
        request=JoiningRequest.model_validate(provider(invocation))
        request.context.assert_current(call.context)
        if request.bom!=call.bom or request.settings!=call.settings: raise ValueError("Joining provider substituted prepared BOM or effective settings")
        connection=next((d for d in call.dependencies if d.owner_id=="wi_interfaces"),None)
        payloads=[p for p in connection.payloads if p.owner_schema=="assembly-connection-query/1"] if connection else []
        if len(payloads)!=1 or connections_owner.ConnectionResult.model_validate_json(payloads[0].data_json).as_reference()!=request.connections.as_reference():
            raise ValueError("Joining proposals require the exact current connection-owner payload")
        scene=next((d for d in call.dependencies if d.owner_id=="wi_scene"),None)
        scenes=[p for p in scene.payloads if p.owner_schema=="planning-scene/1"] if scene else []
        if len(scenes)!=1 or scene_owner.SceneResult.model_validate_json(scenes[0].data_json).as_reference()!=request.connections.request.scene.as_reference():
            raise ValueError("Joining proposals require the exact current scene-owner payload")
        if call.planning_model!=scene.scene or scene.scene!=request.connections.request.scene.model: raise ValueError("Joining provider substituted the prepared model")
        result=propose_joining(request)
        # Success is completion of draft generation, not engineering acceptance.
        # The coordinator must be able to forward these unresolved drafts to the
        # separate specification-validation/handoff owners as optional inputs.
        return cad_entry.CadOwnerResponse(cad_entry.CadOwnerResult(record_id="joining-proposal-owner:"+call.record_id,revision=IMPLEMENTATION_REVISION,
            owner_id=OWNER_ID,stage_id="joining_proposals",call=call.as_reference(),context=call.context,outcome="succeeded",payloads=(owner_payload(result,request),)))
    return cad_entry.CadOwnerBinding(IMPLEMENTATION_REVISION,run)
