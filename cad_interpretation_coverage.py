"""Interpretation coverage and evidence: scoped evidence inventory, never approval."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_intake_validation as intake
import cad_format_adapters as adapters
import cad_assembly_structure as structure
import cad_metadata_pmi as metadata
import cad_part_catalog as catalogue
import cad_feature_recognition as features
import cad_mating_analysis as mates
import cad_fastener_recognition as fasteners
import cad_fastener_locations as locations
import cad_physical_properties as properties
from work_instruction.assembly_contracts import RecordReference, SourceBinding, VersionedRecord
from work_instruction.contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Interpretation coverage and evidence"
OWNER_ID = "cad_coverage"
IMPLEMENTATION_REVISION = "wi-cad-interpretation-coverage-1"
Owner = Literal["intake", "adapters", "structure", "catalogue", "metadata", "features", "mates", "fasteners", "locations", "properties"]
OWNERS = ("intake", "adapters", "structure", "catalogue", "metadata", "features", "mates", "fasteners", "locations", "properties")
State = Literal["recognized", "reported", "partial", "unsupported", "not_present", "not_assessed", "unavailable", "outside_scope"]
InputName = Literal["inventory", "hierarchy", "units", "placement", "geometry", "features", "metadata", "mates", "fasteners", "locations", "mass"]
IntakeResult = intake.IntakeResult
AdapterResult = adapters.AdapterResult
StructureResult = structure.StructureResult
CatalogResult = catalogue.CatalogResult
MetadataResult = metadata.MetadataResult
FeatureResult = features.FeatureResult
MatingResult = mates.MatingResult
FastenerResult = fasteners.FastenerResult
LocationResult = locations.LocationResult
PropertyResult = properties.PropertyResult


def owner_stamp() -> str:
    return sha256(Path(__file__).read_bytes()).hexdigest()


class CoverageRecord(VersionedRecord):
    schema_version: Literal["cad-interpretation-coverage/1"] = "cad-interpretation-coverage/1"


class ExpectedOwner(ContractModel):
    owner: Owner
    reference: RecordReference


class ConsumerQuery(ContractModel):
    consumer_id: Identifier
    occurrence_ids: tuple[Identifier, ...] | None = None
    inputs: Annotated[tuple[InputName, ...], Field(min_length=1)] = ("inventory", "hierarchy", "units", "placement", "geometry")

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique(self.inputs, "consumer inputs")
        if self.occurrence_ids is not None: unique(self.occurrence_ids, "consumer occurrences")
        return self


class CoverageRequest(CoverageRecord):
    owner_sha256: Sha256
    intake: IntakeResult | None = None
    adapters: AdapterResult | None = None
    structure: StructureResult | None = None
    catalogue: CatalogResult | None = None
    metadata: MetadataResult | None = None
    features: FeatureResult | None = None
    mates: MatingResult | None = None
    fasteners: FastenerResult | None = None
    locations: LocationResult | None = None
    properties: PropertyResult | None = None
    expected_owners: tuple[ExpectedOwner, ...] = ()
    consumers: tuple[ConsumerQuery, ...] = ()
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def coherent(self) -> Self:
        unique((r.owner for r in self.expected_owners), "expected owners")
        unique((q.consumer_id for q in self.consumers), "consumer queries")
        results, _ = _closure(self)
        for expected in self.expected_owners:
            if expected.owner in results and expected.reference != results[expected.owner].as_reference():
                raise ValueError("Expected owner differs from current supplied/embedded result")
        known = {o.occurrence_id for o in results["structure"].structure.occurrences} if "structure" in results else set()
        for query in self.consumers:
            if query.occurrence_ids is not None and not set(query.occurrence_ids) <= known:
                raise ValueError("Consumer scope contains unknown canonical occurrences")
        # Context IDs may legitimately differ by owner scope. Overlapping bindings may not.
        sources, refs, settings = {}, {}, {}
        for result in results.values():
            _bind(refs, result.record_id, result.as_reference(), "owner reference")
            for name in ("context", "current_context"):
                context = getattr(result.request, name, None)
                if context:
                    for source in context.sources: _bind(sources, source.source_id, source, "source binding")
                    for ref in context.dependencies: _bind(refs, ref.record_id, ref, "evidence reference")
                    _bind(refs, context.request.record_id, context.request, "context request")
                    for setting in context.settings: _bind(settings, setting.consumer_id, setting, "settings binding")
        return self


def _bind(table, key, value, label):
    if key in table and table[key] != value: raise ValueError("Contradictory " + label + ": " + str(key))
    table[key] = value


def _parents(owner, result):
    request = result.request
    fields = {"intake": (), "adapters": (("intake", "intake"),), "structure": (("adapters", "adapter"),),
        "metadata": (("adapters", "adapter"),), "catalogue": (("structure", "structure"), ("metadata", "metadata")),
        "features": (("catalogue", "catalog"),), "mates": (("features", "features"), ("metadata", "metadata")),
        "fasteners": (("features", "features"), ("metadata", "metadata")),
        "locations": (("fasteners", "identification"), ("mates", "mating")),
        "properties": (("features", "features"), ("metadata", "metadata"))}
    return tuple((name, getattr(request, field)) for name, field in fields[owner] if getattr(request, field) is not None)


def _closure(request):
    results, origins = {}, {}
    def visit(owner, result, origin):
        if owner in results:
            if results[owner].as_reference() != result.as_reference():
                raise ValueError("Contradictory current " + owner + " results")
            origins[owner].add(origin)
            return
        results[owner] = result
        origins[owner] = {origin}
        for parent, value in _parents(owner, result): visit(parent, value, "embedded:" + owner)
    for owner in OWNERS:
        value = getattr(request, owner)
        if value is not None: visit(owner, value, "explicit")
    return results, origins


class OwnerEvidence(ContractModel):
    owner: Owner
    result: RecordReference | None
    expected_reference: RecordReference | None
    origins: tuple[Text, ...]
    status: Literal["result_supplied", "reference_only", "not_supplied"]


class Scope(ContractModel):
    kind: Literal["owner", "source", "native_entity", "definition", "occurrence", "face", "pair", "query", "assembly"]
    source_id: Identifier | None = None
    native_entity: adapters.SourceEntity | None = None
    definition_id: Identifier | None = None
    occurrence_ids: tuple[Identifier, ...] = ()
    entity_id: Identifier | None = None


class CoverageRow(ContractModel):
    row_id: Identifier
    owner: Owner
    result: RecordReference | None
    channel: Identifier
    scope: Scope
    state: State
    original_status: Text
    locator: Text | None
    evidence_json: Text | None
    related_rows: tuple[Identifier, ...] = ()
    detail: Text


class Finding(ContractModel):
    kind: Literal["conflict", "alternative", "limitation", "missing_owner"]
    row_id: Identifier
    detail: Text
    resolution: Literal["retained_without_reconciliation"] = "retained_without_reconciliation"


class ChannelSummary(ContractModel):
    channel: Identifier
    scope_kind: Text
    state: State
    record_count: NonnegativeInteger
    denominator: Literal["emitted_scoped_records_not_whole_assembly"] = "emitted_scoped_records_not_whole_assembly"


class InputAvailability(ContractModel):
    input: InputName
    occurrence_id: Identifier | None
    status: Literal["available", "partial", "unavailable", "not_assessed", "outside_scope"]
    rows: tuple[Identifier, ...]
    detail: Text


class ConsumerAvailability(ContractModel):
    query: ConsumerQuery
    status: Literal["inputs_available", "inputs_available_with_limitations", "missing_inputs", "no_known_population"]
    inputs: tuple[InputAvailability, ...]
    authority: Literal["input_availability_only_not_planning_or_engineering_approval"] = "input_availability_only_not_planning_or_engineering_approval"


LIMITATIONS = (
    "Inventory denominator is retained source identities, not proof of complete source assembly recovery.",
    "Recognition, unsupported, not present and not assessed retain their exact owner/entity scope. Zero detections do not establish absence.",
    "Native entities and executed topology IDs remain separate without explicit owner mappings; edge-role coverage is not invented.",
    "Owner snapshots retain source revisions, settings, mappings, budgets, uncertainties and alternatives; this program does not reconcile them or infer new geometry.",
    "Readiness describes requested consumer input availability only. No engineering approval, physical feasibility, whole-plan acceptance, safety decision or release authority.",
    "Public build/reload verifies current packages through their owner APIs. Captured native reports remain captured evidence, not fresh vendor-reader acceptance.",
)


class CoverageData(ContractModel):
    owners: tuple[OwnerEvidence, ...]
    sources: tuple[SourceBinding, ...]
    definitions: tuple[structure.PartDefinition, ...]
    occurrences: tuple[structure.PartOccurrence, ...]
    inventory_status: Literal["available", "partial", "unavailable", "not_assessed"]
    source_assembly_completeness: Literal["not_established", "incomplete"]
    rows: tuple[CoverageRow, ...]
    summaries: tuple[ChannelSummary, ...]
    findings: tuple[Finding, ...]
    consumers: tuple[ConsumerAvailability, ...]
    limitations: tuple[Text, ...] = LIMITATIONS


def _json(value):
    if isinstance(value, ContractModel): value = value.model_dump(mode="json")
    return canonical_json_bytes(value).decode("utf-8")


def _state(status):
    # Unknown owner statuses are reports, never new absence/recognition claims.
    return {"recognized": "recognized", "recognized_feature": "recognized", "partial": "partial",
        "not_present": "not_present", "unsupported": "unsupported", "unavailable": "unavailable", "failed": "unavailable",
        "not_assessed": "not_assessed", "unassessed": "not_assessed", "budget_exhausted": "not_assessed",
        "runtime_unavailable": "unavailable", "unsupported_input": "unsupported", "unresolved": "partial",
        "unresolved_candidate": "partial", "geometry_description_only": "partial", "unclassified_feature_role": "not_assessed"}.get(status, "reported")


def _derive(request):
    results, origins = _closure(request)
    result_refs={owner:result.as_reference() for owner,result in results.items()}
    expected = {r.owner:r.reference for r in request.expected_owners}
    owners = tuple(OwnerEvidence(owner=o, result=result_refs.get(o),
        expected_reference=expected.get(o), origins=tuple(sorted(origins.get(o, ()))),
        status="result_supplied" if o in results else "reference_only" if o in expected else "not_supplied") for o in OWNERS)
    st = results.get("structure")
    definitions = st.structure.definitions if st else ()
    occurrences = st.structure.occurrences if st else ()
    rows, findings = [], []
    def emit(owner, channel, scope, status, locator=None, value=None, state=None, detail=None, related=()):
        if len(rows) >= request.max_records: raise ValueError("Coverage record limit exceeded; no truncated complete report")
        row = CoverageRow(row_id="coverage-"+sha256(_json([owner,channel,scope.model_dump(mode="json"),locator]).encode()).hexdigest(),
            owner=owner, result=result_refs.get(owner),
            channel=channel, scope=scope, state=state or _state(status), original_status=status,
            locator=locator, evidence_json=_json(value) if value is not None else None, related_rows=related,
            detail=detail or "Original owner evidence retained at its stated scope; no stronger conclusion.")
        rows.append(row)
        return row
    def finding(kind, row, detail): findings.append(Finding(kind=kind, row_id=row.row_id, detail=detail))
    def native_scope(entity): return Scope(kind="native_entity", source_id=entity.source.source_id, native_entity=entity)
    def occ_scope(occ): return Scope(kind="occurrence", occurrence_ids=(occ.occurrence_id,), definition_id=occ.definition_id, source_id=occ.source.source.source_id)
    for owner in OWNERS:
        if owner not in results:
            row = emit(owner,owner,Scope(kind="owner"),"not_supplied",state="not_assessed",detail="Expected owner result not supplied; reason unknown.")
            finding("missing_owner",row,"Missing "+owner+" result; no execution or failure inferred.")
    ir = results.get("intake")
    source_map={}
    for result in results.values():
        for name in ("context","current_context"):
            context=getattr(result.request,name,None)
            if context:
                for source in context.sources: _bind(source_map,source.source_id,source,"source binding")
    sources=tuple(source_map[key] for key in sorted(source_map))
    if ir:
        for i, f in enumerate(ir.files):
            scope=Scope(kind="source",source_id=f.source_id)
            emit("intake","intake",scope,f.dependency_inventory,f"files/{i}",f,state="reported" if f.dependency_inventory=="complete_for_file" else "partial")
            row=emit("intake","units",scope,f.unit_state,f"files/{i}/units",[u.model_dump(mode="json") for u in f.units],state="reported" if f.unit_state=="known" else "partial")
            if f.unit_state=="conflicted": finding("conflict",row,"Original intake unit conflict retained.")
            for j, check in enumerate(f.geometry): emit("intake","geometry_validity",scope,check.status,f"files/{i}/geometry/{j}",check,state="not_assessed" if check.status=="not_checked" else "reported" if check.status=="passed" else "unavailable")
        for i, dep in enumerate(ir.dependencies): emit("intake","dependencies",Scope(kind="source",source_id=dep.reference.owner_source_id),dep.status,f"dependencies/{i}",dep)
    ar=results.get("adapters")
    if ar:
        scope=Scope(kind="source",source_id=ar.request.intake.request.root_source_id)
        emit("adapters","adapter_execution",scope,ar.outcome,"outcome",ar.selection)
        for i, field in enumerate(ar.fields): emit("adapters","source_field:"+field.field,scope,field.status,f"fields/{i}",field)
        if ar.semantics:
            for i, entity in enumerate(ar.semantics.entities): emit("adapters","source_entity",native_scope(entity),"reported",f"semantics/entities/{i}",entity)
        if ar.geometry:
            emit("adapters","translation",scope,"reported","geometry/translation_effects",[e.model_dump(mode="json") for e in ar.geometry.translation_effects])
    if st:
        emit("structure","inventory_scope",Scope(kind="owner"),st.structure.coverage.status,"structure/coverage",st.structure.coverage)
        for i, definition in enumerate(definitions): emit("structure","definition_inventory",Scope(kind="definition",definition_id=definition.definition_id,source_id=definition.source.source.source_id),"reported",f"structure/definitions/{i}",definition)
        for i, occ in enumerate(occurrences):
            emit("structure","inventory",occ_scope(occ),occ.effective_configuration_state,f"structure/occurrences/{i}",occ,state="partial" if occ.effective_configuration_state=="unresolved" else "reported")
            emit("structure","hierarchy",occ_scope(occ),occ.parent_status,f"structure/occurrences/{i}/parent_status",occ.parent_status,state="partial" if occ.parent_status=="unresolved" else "reported")
            emit("structure","placement",occ_scope(occ),"available" if occ.world_transform else "unavailable",f"structure/occurrences/{i}/world_transform",occ.world_transform)
        for i, unresolved in enumerate(st.structure.unresolved_references):
            row=emit("structure","unresolved_reference",Scope(kind="owner"),"partial",f"structure/unresolved_references/{i}",unresolved)
            finding("limitation",row,"Unresolved structure reference retained.")
    cr=results.get("catalogue")
    if cr:
        emit("catalogue","catalogue",Scope(kind="owner"),cr.catalog.coverage.status,"catalog/coverage",cr.catalog.coverage)
        for i, occurrence in enumerate(cr.catalog.occurrences):
            row=emit("catalogue","bom_mapping",occ_scope(occurrence.occurrence),occurrence.bom_mapping.status if occurrence.bom_mapping else "not_assessed",f"catalog/occurrences/{i}",occurrence)
            if occurrence.bom_mapping and occurrence.bom_mapping.status in {"ambiguous","conflicting"}:
                finding("conflict" if occurrence.bom_mapping.status=="conflicting" else "alternative",row,"Original unresolved BOM mapping retained.")
    mr=results.get("metadata")
    if mr:
        scope=Scope(kind="source",source_id=mr.request.adapter.request.intake.request.root_source_id)
        emit("metadata","metadata_scope",scope,mr.metadata.coverage.status,"metadata/coverage",mr.metadata.coverage)
        for i, fact in enumerate(mr.metadata.facts): emit("metadata","metadata_fact",native_scope(fact.original.subject),fact.classification_basis,f"metadata/facts/{i}",fact,state="partial" if fact.issues else "reported")
        for attr, kind in (("alternatives","alternative"),("discrepancies","conflict")):
            for i, item in enumerate(getattr(mr.metadata,attr)):
                row=emit("metadata","metadata_"+attr,native_scope(item.subject),"partial",f"metadata/{attr}/{i}",item)
                finding(kind,row,"Original metadata "+attr+" retained without selecting a winner.")
    fr=results.get("features")
    definition_rows={}
    if fr:
        emit("features","feature_scope",Scope(kind="owner"),"partial","features/coverage",fr.features.coverage)
        for i, execution in enumerate(fr.executions): emit("features","geometry_execution",Scope(kind="owner",entity_id=str(i)),execution.status,f"executions/{i}",execution)
        for i, definition in enumerate(fr.features.definitions):
            scope=Scope(kind="definition",definition_id=definition.definition_id)
            row=emit("features","definition_features",scope,definition.status,f"features/definitions/{i}",definition,state="unavailable" if definition.status=="unavailable" or definition.geometry_json is None else "partial")
            definition_rows[definition.definition_id]=row
            if definition.geometry_json and definition.status!="unavailable":
                geometry=json.loads(definition.geometry_json)
                for j, face in enumerate(geometry["feature_coverage"]["faces"]):
                    emit("features","face_roles",Scope(kind="face",definition_id=definition.definition_id,entity_id=face["face_id"]),face["status"],f"features/definitions/{i}/geometry_json/feature_coverage/faces/{j}",face)
        for i, relation in enumerate(fr.features.relations): emit("features","relation_query",Scope(kind="query",entity_id=relation.query.query_id,occurrence_ids=relation.occurrence_ids),relation.status,f"features/relations/{i}",relation)
    ma=results.get("mates")
    if ma:
        emit("mates","mating_scope",Scope(kind="owner"),"partial","mating/coverage",ma.mating.coverage)
        for i, pair in enumerate(ma.kernel.pairs): emit("mates","geometric_pair",Scope(kind="pair",occurrence_ids=pair.occurrence_ids),pair.status,f"kernel/pairs/{i}",pair)
        for i, declared in enumerate(ma.mating.declared_connections):
            emit("mates","declared_connection",Scope(kind="query",entity_id=declared.record_id,occurrence_ids=tuple(p.occurrence_id for p in declared.participants if p.occurrence_id)),declared.health,f"mating/declared_connections/{i}",declared,state="partial" if declared.issues else "reported")
    fa=results.get("fasteners"); lo=results.get("locations"); pr=results.get("properties")
    for owner,result,field in (("fasteners",fa,"fasteners"),("locations",lo,"locations"),("properties",pr,"properties")):
        if result:
            data=getattr(result,field)
            emit(owner,owner+"_scope",Scope(kind="owner"),"partial",field+"/coverage",data.coverage)
    for occ in occurrences:
        scope=occ_scope(occ)
        drow=definition_rows.get(occ.definition_id)
        related=(drow.row_id,) if drow else ()
        mapped=fr and any(p.occurrence_id==occ.occurrence_id for p in fr.request.placements)
        emit("features","geometry",scope,"definition_local" if drow and drow.evidence_json and json.loads(drow.evidence_json)["geometry_json"] else "unavailable",
            state="reported" if drow and drow.state!="unavailable" and mapped else "partial" if drow and drow.state!="unavailable" else "unavailable" if fr else "not_assessed",
            detail="Executed definition geometry and explicit occurrence geometry mapping are required; recovery/validity claims remain with owners.",related=related)
        emit("features","features",scope,"scoped_definition_evidence" if drow else "not_assessed",state="partial" if drow and drow.state!="unavailable" else "unavailable" if fr else "not_assessed",related=related)
        if mr:
            facts=[(i,f) for i,f in enumerate(mr.metadata.facts) if f.original.subject.identity()==occ.source.identity() or (occ.definition_id and any(d.definition_id==occ.definition_id and d.source.identity()==f.original.subject.identity() for d in definitions))]
            emit("metadata","metadata",scope,"associated_facts" if facts else "no_associated_facts",state="partial" if facts else "not_assessed",
                detail="Only exact occurrence/definition facts associated; document and native-face facts remain at source scope.",related=tuple(r.row_id for r in rows if r.owner=="metadata" and r.locator in {f"metadata/facts/{i}" for i,_ in facts}))
        else: emit("metadata","metadata",scope,"not_supplied",state="not_assessed")
        if ma:
            inside=occ.occurrence_id in ma.mating.coverage.occurrence_scope
            linked=[r for r in rows if r.owner=="mates" and occ.occurrence_id in r.scope.occurrence_ids and r.scope.kind in {"pair","query"}]
            checked=any(r.scope.kind=="pair" and r.state!="unavailable" for r in linked)
            native=any(r.scope.kind=="query" for r in linked)
            state="partial" if checked or native else "unavailable" if linked else "not_assessed" if inside else "outside_scope"
            emit("mates","mates",scope,"native_evidence_outside_geometric_scope" if native and not inside else "in_geometric_scope" if inside else "outside_geometric_scope",
                state=state,related=tuple(r.row_id for r in linked),detail="Geometric discovery is bounded; zero visited pairs is not assessed. Native participant evidence remains available independently of geometric scope.")
        else: emit("mates","mates",scope,"not_supplied",state="not_assessed")
        for owner,result,field in (("fasteners",fa,"fasteners"),("locations",lo,"locations"),("properties",pr,"properties")):
            channel="mass" if owner=="properties" else owner
            items=getattr(result,field).occurrences if result else ()
            found=next(((i,x) for i,x in enumerate(items) if x.occurrence_id==occ.occurrence_id),None)
            if found:
                i,item=found
                status=item.status if owner!="properties" else "available" if item.properties.mass is not None else "unresolved"
                state=_state(status)
                if owner=="properties" and (item.configuration_state!="active" or item.properties.mass is None): state="partial"
                if owner in {"fasteners","locations"} and state=="reported": state="partial"
                row=emit(owner,channel,scope,status,f"{field}/occurrences/{i}",item,state=state)
                if owner=="properties":
                    for detail in item.properties.discrepancies: finding("conflict",row,detail)
                else:
                    for detail in item.ambiguities: finding("alternative",row,detail)
                    if owner=="fasteners" and item.specification_alternatives: finding("alternative",row,"Original specification alternatives retained.")
            else: emit(owner,channel,scope,"outside_request_scope" if result else "not_supplied",state="outside_scope" if result else "not_assessed")
    if pr:
        for i, definition in enumerate(pr.properties.definitions):
            row=emit("properties","definition_properties",Scope(kind="definition",definition_id=definition.definition_id),definition.geometry.status,f"properties/definitions/{i}",definition)
            for detail in definition.properties.discrepancies: finding("conflict",row,detail)
        for i, assembly in enumerate(pr.properties.assemblies): emit("properties","assembly_properties",Scope(kind="assembly",entity_id=assembly.assembly_id,occurrence_ids=assembly.population),"complete_requested_population" if assembly.complete_for_requested_population else "incomplete_requested_population",f"properties/assemblies/{i}",assembly,state="reported" if assembly.complete_for_requested_population else "partial")
    # All owner-level limitations and diagnostics remain accessible without rescoring.
    for owner,result in results.items():
        data=getattr(result,{"structure":"structure","catalogue":"catalog","metadata":"metadata","features":"features","mates":"mating","fasteners":"fasteners","locations":"locations","properties":"properties"}.get(owner,""),result)
        for field in ("limitations","diagnostics"):
            values=getattr(data,field,())
            if values:
                row=emit(owner,field,Scope(kind="owner"),"reported",field if data is result else field+" (owner data)",[v.model_dump(mode="json") if isinstance(v,ContractModel) else v for v in values])
                finding("limitation",row,"Original "+owner+" "+field+" retained.")
    unique((r.row_id for r in rows),"coverage rows")
    counters=Counter((r.channel,r.scope.kind,r.state) for r in rows)
    summaries=tuple(ChannelSummary(channel=c,scope_kind=k,state=s,record_count=n) for (c,k,s),n in sorted(counters.items()))
    consumers=tuple(_consumer(q,occurrences,rows) for q in request.consumers)
    return CoverageData(owners=owners,sources=sources,definitions=definitions,occurrences=occurrences,
        inventory_status=st.structure.coverage.status if st else "not_assessed",
        source_assembly_completeness=st.structure.coverage.assembly_coverage if st else ir.assembly_coverage if ir else "not_established",
        rows=tuple(rows),summaries=summaries,findings=tuple(findings),consumers=consumers)


def _consumer(query, occurrences, rows):
    selected=tuple(o for o in occurrences if query.occurrence_ids is None or o.occurrence_id in query.occurrence_ids)
    inputs=[]
    for occ in selected:
        for channel in query.inputs:
            matches=[r for r in rows if r.channel==channel and ((r.scope.kind=="occurrence" and r.scope.occurrence_ids==(occ.occurrence_id,)) or (channel=="units" and r.scope.kind=="source" and r.scope.source_id==occ.source.source.source_id))]
            states={r.state for r in matches}
            status="not_assessed" if not matches else "unavailable" if states & {"unsupported","unavailable","not_present"} else "not_assessed" if "not_assessed" in states else "outside_scope" if "outside_scope" in states else "partial" if "partial" in states else "available"
            detail="Availability only for this input and occurrence; owner limitations still apply."
            if channel in {"geometry","units","hierarchy"} and status=="partial":
                status="unavailable"
                detail="Required "+channel+" value or occurrence mapping remains unresolved, although a report is present."
            if channel=="mass" and any(r.evidence_json and (json.loads(r.evidence_json)["properties"]["mass"] is None or json.loads(r.evidence_json)["configuration_state"]!="active") for r in matches):
                status="unavailable"
                detail="Required usable active-occurrence mass is unresolved; a physical-property report or subtotal is insufficient."
            inputs.append(InputAvailability(input=channel,occurrence_id=occ.occurrence_id,status=status,rows=tuple(r.row_id for r in matches),detail=detail))
    status="no_known_population" if not selected else "missing_inputs" if any(i.status in {"unavailable","not_assessed","outside_scope"} for i in inputs) else "inputs_available_with_limitations" if any(i.status=="partial" for i in inputs) else "inputs_available"
    return ConsumerAvailability(query=query,status=status,inputs=tuple(inputs))


class CoverageResult(CoverageRecord):
    implementation_revision: Literal["wi-cad-interpretation-coverage-1"] = IMPLEMENTATION_REVISION
    request: CoverageRequest
    coverage: CoverageData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id!=self.request.record_id+":coverage" or self.revision!=self.request.revision: raise ValueError("Coverage result identity differs from request")
        if _json(self.coverage)!=_json(_derive(self.request)): raise ValueError("Coverage snapshot differs from current owner evidence")
        return self

    def assert_current(self, request):
        if self.request.as_reference()!=CoverageRequest.model_validate(request).as_reference(): raise ValueError("Stale coverage sources/owners/settings/scope")


@dataclass(frozen=True)
class CoverageRuntime:
    """Live owner packages, never serialized or replaced by result references."""
    packages: tuple[object, ...] = ()


@dataclass(frozen=True)
class CoveragePackage:
    result: CoverageResult
    runtime: CoverageRuntime

    def assert_current(self, request):
        reload_interpretation_coverage(self.result.model_dump_json(),request,self.runtime)


def _runtime(request, runtime):
    if request.owner_sha256!=owner_stamp(): raise ValueError("Coverage owner code differs from requested version")
    results,_=_closure(request)
    kinds={intake.PreservedIntake:"intake",adapters.AdaptedPackage:"adapters",structure.StructuredAssembly:"structure",
        catalogue.CatalogPackage:"catalogue",metadata.MetadataPackage:"metadata",features.FeaturePackage:"features",
        mates.MatingPackage:"mates",fasteners.FastenerPackage:"fasteners",locations.LocationPackage:"locations",properties.PropertyPackage:"properties"}
    child_fields={"intake":(),"adapters":(),"structure":("source",),"catalogue":("structure","metadata"),"metadata":("source",),
        "features":("catalog",),"mates":("features","metadata"),"fasteners":("features","metadata"),"locations":("identification","mating"),"properties":("features","metadata")}
    child_owners={"source":"adapters","structure":"structure","metadata":"metadata","catalog":"catalogue",
        "features":"features","identification":"fasteners","mating":"mates"}
    packages={}; byte_bindings={}; inventories={}; nested=set(); seen=set()
    def visit(package, child=False):
        owner=kinds.get(type(package))
        if owner is None: raise ValueError("Unsupported coverage runtime package")
        if child: nested.add(owner)
        if id(package) in seen: return
        seen.add(id(package))
        if owner not in results or package.result.as_reference()!=results[owner].as_reference(): raise ValueError("Missing/stale coverage runtime owner: "+owner)
        packages.setdefault(owner,package)
        for field in ("originals","artifacts","bom_originals"):
            values=getattr(package,field,{})
            _bind(inventories,(owner,field),tuple(sorted((key,sha256(value).hexdigest()) for key,value in values.items())),"runtime byte inventory")
            for key,value in values.items():
                _bind(byte_bindings,(field,key),sha256(value).hexdigest(),"runtime bytes")
        for field in child_fields[owner]:
            value=getattr(package,field)
            expected=child_owners[field]
            required=any(name==expected for name,_ in _parents(owner,package.result))
            if value is None:
                if required: raise ValueError("Missing required runtime parent: "+owner+"."+field)
            else:
                if not required or kinds.get(type(value))!=expected:
                    raise ValueError("Wrong runtime parent type/edge: "+owner+"."+field)
                visit(value,True)
        # Adapter packages contain original bytes but embed the intake result only.
        if owner=="adapters": visit(intake.PreservedIntake(package.result.request.intake,package.originals),True)
    for package in runtime.packages: visit(package)
    if set(packages)!=set(results): raise ValueError("Live packages required for every supplied or embedded coverage owner")
    # Replaying maximal packages verifies their parent chain. Explicit duplicate byte inventories were compared above.
    for owner,package in packages.items():
        if owner in nested: continue
        result=package.result; serialized=result.model_dump_json(); req=result.request
        if owner=="intake": intake.reload_cad_intake(serialized,req,package.originals)
        elif owner=="adapters": adapters.reload_adapted_package(serialized,req,package.originals,package.artifacts)
        elif owner=="structure": structure.reload_assembly_structure(serialized,req,package.source)
        elif owner=="catalogue": catalogue.reload_part_catalog(serialized,req,package.structure,package.metadata,package.bom_originals)
        elif owner=="metadata": metadata.reload_cad_metadata(serialized,req,package.source)
        elif owner=="features": features.reload_part_features(serialized,req,package.catalog)
        elif owner=="mates": mates.reload_mating_analysis(serialized,req,package.features,package.metadata)
        elif owner=="fasteners": fasteners.reload_fastener_identification(serialized,req,package.features,package.metadata)
        elif owner=="locations": locations.reload_fastener_locations(serialized,req,package.identification,package.mating)
        elif owner=="properties": properties.reload_physical_properties(serialized,req,package.features,package.metadata)


def build_interpretation_coverage(request: CoverageRequest, runtime: CoverageRuntime) -> CoveragePackage:
    request=CoverageRequest.model_validate(request)
    _runtime(request,runtime)
    return CoveragePackage(CoverageResult(record_id=request.record_id+":coverage",revision=request.revision,request=request,coverage=_derive(request)),runtime)


def reload_interpretation_coverage(serialized: str | bytes, current_request: CoverageRequest, runtime: CoverageRuntime) -> CoveragePackage:
    result=CoverageResult.model_validate_json(serialized)
    result.assert_current(current_request)
    rebuilt=build_interpretation_coverage(current_request,runtime)
    if result.as_reference()!=rebuilt.result.as_reference(): raise ValueError("Coverage snapshot differs from current replay")
    return rebuilt


class SceneEvidenceHandoff(CoverageRecord):
    coverage_result: RecordReference
    availability: ConsumerAvailability
    sources: tuple[SourceBinding, ...]
    owners: tuple[OwnerEvidence, ...]
    limitations: tuple[Text, ...]
    consumer: Literal["Planning scene adapter"] = "Planning scene adapter"
    authority: Literal["evidence_reference_not_a_planning_scene_or_acceptance"] = "evidence_reference_not_a_planning_scene_or_acceptance"


def scene_evidence_handoff(package: CoveragePackage, current_request: CoverageRequest, consumer_id: str) -> SceneEvidenceHandoff:
    checked=reload_interpretation_coverage(package.result.model_dump_json(),current_request,package.runtime).result
    available=next((q for q in checked.coverage.consumers if q.query.consumer_id==consumer_id),None)
    if available is None: raise ValueError("Scene handoff requires an explicit consumer query")
    return SceneEvidenceHandoff(record_id=checked.record_id+":scene:"+consumer_id,revision=checked.revision,
        coverage_result=checked.as_reference(),availability=available,sources=checked.coverage.sources,owners=checked.coverage.owners,limitations=checked.coverage.limitations)
