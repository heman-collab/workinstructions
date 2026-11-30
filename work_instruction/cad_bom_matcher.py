"""cad_bom_matcher.py: version-bound WI matching and scoped property handoff.

The upstream matcher remains unchanged. Explicit source associations with unknown
BOM product numbers are retained declarations, not invented product identities.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal, Mapping, Self

from pydantic import Field, model_validator

import cad_bom_matcher as upstream
import cad_assembly_structure as structure
import cad_metadata_pmi as metadata
from . import assembly_requirements as requirements
from . import assembly_measurements as measurements
from . import plan
from .assembly_contracts import BomQuantity, ContractContext, OccurrenceMapping, Quantity, RecordReference, SourceBinding, SourceRecord, VersionedRecord
from .contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME="cad_bom_matcher.py"
OWNER_ID="plan_matcher"
IMPLEMENTATION_REVISION="wi-cad-bom-matcher-1"
Refs=Annotated[tuple[RecordReference,...],Field(min_length=1)]
IdentityField=Literal["part_number","product_revision"]
StructureResult=structure.StructureResult
MetadataResult=metadata.MetadataResult


class MatchingRecord(VersionedRecord):
    schema_version: Literal["wi-cad-bom-matching/1"]="wi-cad-bom-matching/1"


class CodeBinding(ContractModel):
    module: Identifier
    sha256: Sha256


class MatchingEngine(ContractModel):
    code: tuple[CodeBinding,...]
    pint_version: Text
    upstream_schema: Literal["stonair-cad-bom-matches-1"]="stonair-cad-bom-matches-1"


def engine_stamp():
    import pint
    import routing_requirements
    from backend.app.core import measurements as core_units
    modules=(upstream,requirements,measurements,core_units,routing_requirements,plan)
    return MatchingEngine(code=(CodeBinding(module=__name__,sha256=sha256(Path(__file__).read_bytes()).hexdigest()),
        *(CodeBinding(module=m.__name__,sha256=sha256(Path(m.__file__).read_bytes()).hexdigest()) for m in modules)),pint_version=pint.__version__)


class Subject(ContractModel):
    kind: Literal["definition","occurrence","bom_row"]
    target_id: Identifier


class IdentityDeclaration(MatchingRecord):
    subject: Subject
    field: IdentityField
    value: Text
    evidence: Refs
    statement: Text


class ExplicitAssociation(MatchingRecord):
    scope: Literal["instance","definition"]
    cad_id: Identifier
    bom_row_id: Identifier
    evidence: Refs
    statement: Text


class QuantityScope(MatchingRecord):
    bom_row_id: Identifier
    occurrence_ids: tuple[Identifier,...]
    source_basis: Literal["per_parent","per_assembly","run_total","unresolved"]
    meaning: Literal["row_quantity_is_total_for_this_retained_cad_population"]="row_quantity_is_total_for_this_retained_cad_population"
    evidence: Refs
    statement: Text


class ScopedObservation(ContractModel):
    subject: Subject
    observation: requirements.RequirementObservation
    # Applies to BOM-row observations; CAD subjects already name a definition/occurrence.
    bom_scope: Literal["per_associated_occurrence","row_total","unresolved"]="unresolved"

    @model_validator(mode="after")
    def scope(self)->Self:
        if self.observation.owner_id!=self.subject.target_id: raise ValueError("Property observation must retain its exact supplied subject")
        if self.subject.kind!="bom_row" and self.bom_scope!="unresolved": raise ValueError("BOM allocation scope cannot relabel a CAD property")
        return self


def bom_reference(bom):
    return plan.record_reference(bom,"bom-preparation:"+bom.source.source_id,bom.source.revision)


def _bind(table,key,value,label):
    if key in table and table[key]!=value: raise ValueError("Contradictory "+label+": "+str(key))
    table[key]=value


def _encoded(value):
    if isinstance(value,ContractModel): value=value.model_dump(mode="json")
    return canonical_json_bytes(value).decode("utf-8")


def _id(prefix,*values):
    return prefix+sha256(_encoded([v.model_dump(mode="json") if isinstance(v,ContractModel) else v for v in values]).encode()).hexdigest()


class MatchingRequest(MatchingRecord):
    structure: StructureResult
    metadata: MetadataResult | None = None
    bom: plan.BomPreparation
    context: ContractContext
    engine: MatchingEngine
    occurrence_ids: tuple[Identifier,...] | None = None
    identity_declarations: tuple[IdentityDeclaration,...] = ()
    associations: tuple[ExplicitAssociation,...] = ()
    quantity_scopes: tuple[QuantityScope,...] = ()
    observations: tuple[ScopedObservation,...] = ()
    max_records: PositiveInteger = 100000

    @model_validator(mode="after")
    def current(self)->Self:
        definitions={d.definition_id:d for d in self.structure.structure.definitions}
        occurrences={o.occurrence_id:o for o in self.structure.structure.occurrences}
        rows={r.row_id:r for r in self.bom.rows}
        unique((r.row_id for r in self.bom.rows),"BOM rows")
        if self.occurrence_ids is not None:
            unique(self.occurrence_ids,"matching occurrence scope")
            if not set(self.occurrence_ids)<=occurrences.keys(): raise ValueError("Unknown matching occurrence")
        if self.metadata and self.metadata.request.adapter.as_reference()!=self.structure.request.adapter.as_reference():
            raise ValueError("Matching metadata differs from current structure adapter")
        source_map={s.source_id:s for s in self.context.sources}
        refs={r.record_id:r for r in self.context.dependencies}
        for result in (self.structure,*((self.metadata,) if self.metadata else ())):
            if refs.get(result.record_id)!=result.as_reference(): raise ValueError("Missing/stale matching parent reference")
        ref=bom_reference(self.bom)
        if refs.get(ref.record_id)!=ref: raise ValueError("Missing/stale prepared BOM reference")
        required_sources=(*self.structure.request.adapter.request.intake.request.context.sources,self.bom.source)
        for source in required_sources:
            if source_map.get(source.source_id)!=source: raise ValueError("Missing/stale CAD/BOM source binding")
        if self.metadata and self.metadata.request.current_context:
            other=self.metadata.request.current_context
            for source in other.sources:
                if source.source_id in source_map and source_map[source.source_id]!=source: raise ValueError("Contradictory metadata source binding")
            for ref in other.dependencies:
                if ref.record_id in refs and refs[ref.record_id]!=ref: raise ValueError("Contradictory metadata evidence binding")
        for base in self.bom.bases:
            if refs.get(base.evidence.record_id)!=base.evidence: raise ValueError("Missing/stale BOM quantity basis evidence")
        records=(*self.identity_declarations,*self.associations,*self.quantity_scopes,*(o.observation for o in self.observations))
        unique((r.record_id for r in records),"matching declaration/observation IDs")
        for record in records:
            if refs.get(record.record_id)!=record.as_reference(): raise ValueError("Missing/stale supplied matching declaration or observation")
            evidence=getattr(record,"evidence",())
            if any(refs.get(r.record_id)!=r for r in evidence): raise ValueError("Missing/stale declaration evidence")
        registries={"definition":definitions,"occurrence":occurrences,"bom_row":rows}
        for item in (*self.identity_declarations,*self.observations):
            if item.subject.target_id not in registries[item.subject.kind]: raise ValueError("Unknown identity/property subject")
        # Multiple competing declarations are deliberately retained as conflicts.
        for association in self.associations:
            if association.cad_id not in (occurrences if association.scope=="instance" else definitions) or association.bom_row_id not in rows:
                raise ValueError("Association references unknown CAD or BOM identity")
        unique((q.bom_row_id for q in self.quantity_scopes),"quantity scope rows")
        population=set(self.occurrence_ids) if self.occurrence_ids is not None else set(occurrences)
        for scope in self.quantity_scopes:
            unique(scope.occurrence_ids,"quantity population")
            if scope.bom_row_id not in rows or set(scope.occurrence_ids)!=population: raise ValueError("Quantity scope must bind the exact requested CAD population")
            if scope.source_basis!=rows[scope.bom_row_id].quantity.basis: raise ValueError("Quantity scope contradicts original BOM basis")
        for item in self.observations:
            observation=item.observation
            subject_source=self.bom.source if item.subject.kind=="bom_row" else registries[item.subject.kind][item.subject.target_id].source.source
            expected_kind="bom" if item.subject.kind=="bom_row" else "cad"
            if not any(s.binding==subject_source and s.kind==expected_kind for s in observation.sources):
                raise ValueError("Property lacks its exact CAD/BOM subject source")
            for source in observation.sources:
                if source_map.get(source.binding.source_id)!=source.binding or refs.get(source.record.record_id)!=source.record:
                    raise ValueError("Missing/stale property source evidence")
            if observation.verification_report and refs.get(observation.verification_report.record_id)!=observation.verification_report:
                raise ValueError("Missing/stale property verification report")
        _prepared(self.bom)
        return self


def _prepared(bom):
    parsed=json.loads(bom.original_json)
    source=SourceRecord(source_id=bom.source.source_id,revision=bom.source.revision,kind="bom",declared_format="prepared_parser_report",
        location="source-bound prepared BOM",availability="available",content_sha256=bom.source.content_sha256)
    rebuilt=plan.adapt_prepared_bom(parsed,source,bom.bases)
    if rebuilt!=bom: raise ValueError("Prepared BOM rows/bases/issues differ from retained parser evidence")
    return {r.row_id:raw for r,raw in zip(bom.rows,parsed["rows"],strict=True)}


class IdentityEvidence(ContractModel):
    subject: Subject
    field: IdentityField
    value: Text
    basis: Literal["exact_source_product_field","explicit_meaning_declaration"]
    evidence: Refs
    locator: Text


class IdentityAssessment(ContractModel):
    subject: Subject
    evidence: tuple[IdentityEvidence,...]
    part_number: Text | None
    product_revision: Text | None
    conflicting_fields: tuple[IdentityField,...]
    status: Literal["declared","partial","unresolved","conflicting"]


class OccurrenceMatch(ContractModel):
    occurrence_id: Identifier
    definition_id: Identifier | None
    configuration_state: Literal["active","suppressed","unresolved"]
    status: Literal["matched","unmatched","ambiguous","conflict","not_assessed"]
    bom_row_id: Identifier | None
    candidate_row_ids: tuple[Identifier,...]
    declared_row_ids: tuple[Identifier,...]
    basis: Text
    part_number_comparison: Literal["confirmed","unverified","conflicting"]
    product_revision_comparison: Literal["confirmed","unverified","conflicting"]
    evidence: Refs
    issues: tuple[Text,...]


class QuantityReconciliation(ContractModel):
    bom_row_id: Identifier
    original_quantity: BomQuantity
    scope: QuantityScope | None
    conversion: measurements.ConversionResult | None
    expected_instances: NonnegativeInteger | None
    known_matched_instances: NonnegativeInteger
    unresolved_occurrence_ids: tuple[Identifier,...]
    status: Literal["balanced_in_declared_scope","mismatch_in_declared_scope","unresolved"]
    difference: int | None
    basis: Literal["retained_occurrences_in_declared_population_not_whole_source_assembly"]="retained_occurrences_in_declared_population_not_whole_source_assembly"
    issues: tuple[Text,...]


class PropertyComparison(MatchingRecord):
    occurrence_id: Identifier
    definition_id: Identifier
    bom_row_id: Identifier
    originals: tuple[ScopedObservation,...]
    reconciliation: requirements.RequirementsResult
    inherited_discrepancies: tuple[metadata.SuppliedDiscrepancy,...]
    status: Literal["resolved","provisional","conflict","unresolved"]
    authority: Literal["occurrence_row_comparison_only_not_definition_wide_requirements"]="occurrence_row_comparison_only_not_definition_wide_requirements"


class UnassessedProperty(ContractModel):
    observation: RecordReference
    subject: Subject
    reason: Text


class MatchingCoverage(ContractModel):
    known_occurrences: NonnegativeInteger
    selected_occurrences: NonnegativeInteger
    upstream_compared_occurrences: NonnegativeInteger
    matched_occurrences: NonnegativeInteger
    unresolved_occurrences: NonnegativeInteger
    outside_scope_occurrence_ids: tuple[Identifier,...]
    missing_definition_occurrence_ids: tuple[Identifier,...]
    bom_rows_without_product_number: tuple[Identifier,...]
    unused_definition_ids: tuple[Identifier,...]
    unassociated_property_subjects: tuple[Subject,...]
    source_inventory: structure.StructureCoverage
    assembly_completeness: Literal["not_established"]="not_established"


LIMITATIONS=(
    "Physical occurrences retain source identities; definitions, display names and BOM quantities never create or merge occurrences.",
    "Only exact source product fields or explicit evidenced meaning declarations provide product numbers/revisions. Artifact revision labels are not product revisions.",
    "Unknown BOM product-number associations are explicit source declarations, not upstream inferred matches; missing product comparison remains unverified.",
    "Quantities compare positive integer piece counts only under an explicit total-for-current-population declaration. No rounding, hierarchy expansion or build-quantity multiplication.",
    "Per-parent/unresolved quantity bases need a separately evidenced total for the requested CAD population; they are not compared as totals here.",
    "Counts refer to the declared retained occurrence population, including its recorded configuration states; balanced scoped counts do not establish complete source assembly recovery.",
    "Property comparisons remain bound to one occurrence, its definition and one BOM row. They are not definition-wide requirements or engineering suitability decisions.",
    "Prepared parser/native reports retain their captured provenance; byte checks bind their sources but do not authenticate their extraction or establish native vendor acceptance.",
    "No source winner, sequence validation, physical feasibility, instruction or release approval is emitted.",
)


class MatchingData(ContractModel):
    sources: tuple[SourceBinding,...]
    identities: tuple[IdentityAssessment,...]
    upstream_input_json: Text
    upstream_result_json: Text
    occurrences: tuple[OccurrenceMatch,...]
    mappings: tuple[OccurrenceMapping,...]
    quantities: tuple[QuantityReconciliation,...]
    property_observations: tuple[ScopedObservation,...]
    property_comparisons: tuple[PropertyComparison,...]
    unassessed_properties: tuple[UnassessedProperty,...]
    metadata_discrepancies: tuple[metadata.SuppliedDiscrepancy,...]
    unmatched_bom_row_ids: tuple[Identifier,...]
    coverage: MatchingCoverage
    limitations: tuple[Text,...]=LIMITATIONS


def _subject_source(request,subject):
    if subject.kind=="bom_row": return request.bom.source
    values=request.structure.structure.definitions if subject.kind=="definition" else request.structure.structure.occurrences
    field="definition_id" if subject.kind=="definition" else "occurrence_id"
    return next(v.source.source for v in values if getattr(v,field)==subject.target_id)


def _native_subject(request,entity):
    for kind,values,field in (("definition",request.structure.structure.definitions,"definition_id"),("occurrence",request.structure.structure.occurrences,"occurrence_id")):
        for value in values:
            if value.source.identity()==entity.identity(): return Subject(kind=kind,target_id=getattr(value,field))
    return None


def _identities(request,raw_rows):
    records=[]; br=bom_reference(request.bom)
    if request.metadata:
        for fact in request.metadata.metadata.facts:
            subject=_native_subject(request,fact.original.subject)
            field={"part_number":"part_number","product_revision":"product_revision"}.get(fact.original.name)
            if subject and field and fact.representation!="graphical_annotations" and isinstance(fact.original.value,str) and fact.original.value.strip():
                records.append(IdentityEvidence(subject=subject,field=field,value=fact.original.value,basis="exact_source_product_field",evidence=(request.metadata.as_reference(),),locator=fact.fact_id))
    for row_id,raw in raw_rows.items():
        for name,value in raw.get("raw_fields",{}).items():
            field={"part number":"part_number","product revision":"product_revision","part revision":"product_revision"}.get(" ".join(str(name).strip().casefold().split()))
            # Render exact finite scalar identifiers losslessly from the retained
            # parser value. This is not numeric equivalence or a revision ordering.
            if type(value) is int: value=str(value)
            elif type(value) is float and isfinite(value): value=repr(value)
            if field and isinstance(value,str) and value.strip() and not value.startswith("="):
                records.append(IdentityEvidence(subject=Subject(kind="bom_row",target_id=row_id),field=field,value=value,basis="exact_source_product_field",evidence=(br,),locator="raw_fields/"+name))
    for declaration in request.identity_declarations:
        records.append(IdentityEvidence(subject=declaration.subject,field=declaration.field,value=declaration.value,basis="explicit_meaning_declaration",evidence=(declaration.as_reference(),*declaration.evidence),locator=declaration.record_id))
    subjects=(*[Subject(kind="definition",target_id=d.definition_id) for d in request.structure.structure.definitions],
        *[Subject(kind="occurrence",target_id=o.occurrence_id) for o in request.structure.structure.occurrences],*[Subject(kind="bom_row",target_id=r.row_id) for r in request.bom.rows])
    assessments=[]
    for subject in subjects:
        evidence=tuple(e for e in records if e.subject==subject)
        values={field:{e.value for e in evidence if e.field==field} for field in ("part_number","product_revision")}
        conflicts=tuple(field for field,v in values.items() if len(v)>1)
        numbers=values["part_number"]; revisions=values["product_revision"]
        assessments.append(IdentityAssessment(subject=subject,evidence=evidence,part_number=next(iter(numbers)) if len(numbers)==1 else None,
            product_revision=next(iter(revisions)) if len(revisions)==1 else None,conflicting_fields=conflicts,
            status="conflicting" if conflicts else "declared" if numbers and revisions else "partial" if evidence else "unresolved"))
    return tuple(assessments)


def _properties(request,raw_rows):
    observations=list(request.observations)
    br=bom_reference(request.bom)
    def observed(subject,property,value,ref,locator,kind="text",unit=None,purpose="physical_value",issues=(),status="declared"):
        source=_subject_source(request,subject)
        observation=requirements.RequirementObservation(record_id=_id("matching-property-",subject,property,ref,locator),revision=request.revision,
            owner_id=subject.target_id,property=property,quantity_kind=kind,value=value,unit=unit,status=status,purpose=purpose,
            basis="Retained exact CAD/BOM source property; no suitability or source winner",sources=(requirements.RequirementSource(record=ref,binding=source,kind="bom" if subject.kind=="bom_row" else "cad",locator=locator),),
            unresolved_reason="; ".join(issues) if issues else None)
        observations.append(ScopedObservation(subject=subject,observation=observation,bom_scope="per_associated_occurrence" if subject.kind=="bom_row" else "unresolved"))
    if request.metadata:
        for fact in request.metadata.metadata.facts:
            subject=_native_subject(request,fact.original.subject)
            if not subject or fact.category in {"units","annotation","unclassified"} or fact.representation=="graphical_annotations": continue
            value=fact.original.value
            if isinstance(value,Quantity): observed(subject,fact.category,value.value,request.metadata.as_reference(),fact.fact_id,value.quantity_kind,value.unit,"manufacturing_tolerance" if fact.category=="tolerance" else "physical_value",fact.issues)
            elif isinstance(value,str): observed(subject,fact.category,value,request.metadata.as_reference(),fact.fact_id,issues=fact.issues)
    for row_id,raw in raw_rows.items():
        value=raw.get("fields",{}).get("material")
        if isinstance(value,str) and value.strip() and not value.startswith("="):
            unresolved = "unresolved_material" in raw.get("gaps", ())
            observed(Subject(kind="bom_row",target_id=row_id),"material",None if unresolved else value,br,"fields/material",
                status="unresolved" if unresolved else "declared",
                issues=("Source explicitly leaves material unspecified: "+value,) if unresolved else ())
    unique((o.observation.record_id for o in observations),"projected property observations")
    return tuple(observations)


def _derive(request):
    request_ref=request.as_reference()
    raw_rows=_prepared(request.bom)
    identities=_identities(request,raw_rows)
    identity={(i.subject.kind,i.subject.target_id):i for i in identities}
    definitions={d.definition_id:d for d in request.structure.structure.definitions}
    occurrences=request.structure.structure.occurrences
    rows={r.row_id:r for r in request.bom.rows}
    selected=set(request.occurrence_ids) if request.occurrence_ids is not None else {o.occurrence_id for o in occurrences}
    parent_ref=request.structure.as_reference(); br=bom_reference(request.bom)
    def cad_record(kind,target,name,definition_id=None):
        ident=identity[(kind,target)]
        value={"id":target,"name":name,"part_number":ident.part_number,"revision":ident.product_revision}
        if definition_id is not None: value["part_id"]=definition_id
        return value
    supported_rows={r.row_id for r in request.bom.rows if identity[("bom_row",r.row_id)].part_number and not identity[("bom_row",r.row_id)].conflicting_fields}
    bom_inputs=[dict(row_id=r.row_id,part_number=identity[("bom_row",r.row_id)].part_number,revision=identity[("bom_row",r.row_id)].product_revision,
        name=r.description,quantity=None,reference=br.record_id+"/"+r.source_row_id) for r in request.bom.rows if r.row_id in supported_rows]
    cad_inputs={"parts":[cad_record("definition",d.definition_id,d.source.display_name) for d in definitions.values()],
        "instances":[cad_record("occurrence",o.occurrence_id,o.source.display_name,o.definition_id) for o in occurrences if o.occurrence_id in selected and o.definition_id in definitions]}
    assoc_groups={}
    for a in request.associations: assoc_groups.setdefault((a.scope,a.cad_id),[]).append(a)
    mappings=[dict(scope=key[0],cad_id=key[1],bom_row_id=values[0].bom_row_id,reference=values[0].record_id) for key,values in assoc_groups.items()
        if len({a.bom_row_id for a in values})==1 and values[0].bom_row_id in supported_rows and (key[0]=="definition" or any(i["id"]==key[1] for i in cad_inputs["instances"]))]
    upstream_input=dict(bom_rows=bom_inputs,cad=cad_inputs,mappings=mappings)
    raw=upstream.match_cad_bom(**upstream_input)
    by_occ={r["instance_id"]:r for r in raw["instances"]}
    matches=[]
    for occ in occurrences:
        explicit=(*assoc_groups.get(("instance",occ.occurrence_id),()),*assoc_groups.get(("definition",occ.definition_id),()))
        declared=tuple(sorted({a.bom_row_id for a in explicit}))
        evidence=tuple(dict.fromkeys((parent_ref,br,*((request.metadata.as_reference(),) if request.metadata else ()),*(a.as_reference() for a in explicit),
            *(ref for a in explicit for ref in a.evidence),*(ref for kind,target in (("occurrence",occ.occurrence_id),("definition",occ.definition_id)) if (kind,target) in identity for item in identity[(kind,target)].evidence for ref in item.evidence))))
        relevant=[identity[("occurrence",occ.occurrence_id)],*([identity[("definition",occ.definition_id)]] if occ.definition_id in definitions else [])]
        numbers={i.part_number for i in relevant if i.part_number};revisions={i.product_revision for i in relevant if i.product_revision}
        number_claims={e.value for i in relevant for e in i.evidence if e.field=="part_number"}
        identity_conflict=any(i.conflicting_fields for i in relevant) or len(numbers)>1 or len(revisions)>1
        original=by_occ.get(occ.occurrence_id)
        status="not_assessed";chosen=None;candidates=declared;basis="not_assessed";issues=[];number_check=revision_check="unverified"
        if occ.occurrence_id not in selected: issues.append("Occurrence outside requested matching population")
        elif occ.definition_id not in definitions: issues.append("Occurrence has no resolved current definition; explicit associations retained without inventing one")
        elif identity_conflict:
            status="conflict";basis="contradictory_cad_identity";issues.append("Current CAD product identity declarations conflict")
            candidates=tuple(sorted(set(declared)|{rid for rid in rows if number_claims & {e.value for e in identity[("bom_row",rid)].evidence if e.field=="part_number"}}))
            number_check="conflicting" if len(numbers)>1 or any("part_number" in i.conflicting_fields for i in relevant) else "unverified"
            revision_check="conflicting" if len(revisions)>1 or any("product_revision" in i.conflicting_fields for i in relevant) else "unverified"
        elif len(declared)>1:
            status="conflict";basis="conflicting_explicit_associations";issues.append("Supplied instance/definition associations disagree; no winner selected")
        elif declared:
            row_identity=identity[("bom_row",declared[0])]
            number_check="confirmed" if numbers and row_identity.part_number and next(iter(numbers))==row_identity.part_number else "conflicting" if numbers and row_identity.part_number else "unverified"
            revision_check="confirmed" if revisions and row_identity.product_revision and next(iter(revisions))==row_identity.product_revision else "conflicting" if revisions and row_identity.product_revision else "unverified"
            if row_identity.conflicting_fields or "conflicting" in (number_check,revision_check):
                status="conflict";basis="explicit_association_identity_conflict";issues.append("Explicit association contradicts known product identities or targets conflicting BOM identity evidence")
            elif row_identity.part_number is None:
                status="matched";chosen=declared[0];basis="explicit_source_association_unknown_bom_product_number"
                issues.append("Association declared against exact source IDs; BOM product number comparison remains unverified")
            else:
                status=original["status"];chosen=original["bom_row_id"];basis=original["basis"] or "unresolved_upstream";issues.extend(original["issues"])
        else:
            status=original["status"];chosen=original["bom_row_id"];candidates=tuple(original["candidate_row_ids"]);basis=original["basis"] or "no_established_identity";issues.extend(original["issues"])
            if chosen:
                ri=identity[("bom_row",chosen)]
                number_check="confirmed" if numbers and ri.part_number else "unverified"
                revision_check="confirmed" if revisions and ri.product_revision else "unverified"
            # Retain rows implicated by known conflicting product claims even when the old API empties candidates.
            if status=="conflict" and not candidates:
                candidates=tuple(rid for rid in rows if numbers & {e.value for e in identity[("bom_row",rid)].evidence if e.field=="part_number"})
            contradictory=tuple(rid for rid in rows if identity[("bom_row",rid)].conflicting_fields and numbers & {e.value for e in identity[("bom_row",rid)].evidence if e.field=="part_number"})
            if contradictory:
                candidates=tuple(sorted(set(candidates)|set(contradictory)|({chosen} if chosen else set())))
                status="conflict";chosen=None;basis="conflicting_bom_identity_evidence"
                issues.append("Potential BOM product identities conflict; no automatic source winner selected")
        if number_check=="unverified": issues.append("Product number agreement is not verified on both source sides")
        if revision_check=="unverified": issues.append("Product revision agreement is not verified; source artifact revision labels are independent")
        matches.append(OccurrenceMatch(occurrence_id=occ.occurrence_id,definition_id=occ.definition_id,configuration_state=occ.effective_configuration_state,
            status=status,bom_row_id=chosen,candidate_row_ids=candidates,declared_row_ids=declared,basis=basis,
            part_number_comparison=number_check,product_revision_comparison=revision_check,evidence=evidence,issues=tuple(dict.fromkeys(issues))))
    source_map={s.source_id:s for s in request.context.sources}
    if request.metadata and request.metadata.request.current_context:
        for source in request.metadata.request.current_context.sources: _bind(source_map,source.source_id,source,"metadata source binding")
    canonical=[]
    for match,occ in zip(matches,occurrences,strict=True):
        associated=(match.bom_row_id,) if match.bom_row_id else tuple(sorted(set(match.candidate_row_ids)|set(match.declared_row_ids)))
        state={"matched":"matched","unmatched":"cad_only","ambiguous":"ambiguous","conflict":"conflicting","not_assessed":"ambiguous"}[match.status]
        canonical.append(OccurrenceMapping(mapping_id=_id("cad-bom-association-",request_ref,match.occurrence_id),status=state,occurrence_id=match.occurrence_id,
            bom_row_ids=associated,source_bindings=tuple(dict.fromkeys((occ.source.source,*((request.bom.source,) if associated else ())))),evidence_references=match.evidence,
            issue=None if state=="matched" else "; ".join(match.issues) or "No confirmed CAD/BOM association in the supplied scope"))
    used={m.bom_row_id for m in matches if m.bom_row_id}
    implicated={rid for m in canonical for rid in m.bom_row_ids}
    for row in request.bom.rows:
        if row.row_id not in implicated:
            canonical.append(OccurrenceMapping(mapping_id=_id("bom-without-association-",request_ref,row.row_id),status="bom_only",occurrence_id=None,bom_row_ids=(row.row_id,),
                source_bindings=(request.bom.source,),evidence_references=(br,parent_ref),issue="No confirmed or explicit candidate occurrence association; this does not establish physical absence"))
    quantities=tuple(_quantity(request,row,matches,identity) for row in request.bom.rows)
    observations=_properties(request,raw_rows)
    comparisons=[];associated_observations=set()
    for match in matches:
        if match.status!="matched" or match.definition_id is None: continue
        applicable=tuple(o for o in observations if (o.subject.kind,o.subject.target_id) in {("definition",match.definition_id),("occurrence",match.occurrence_id),("bom_row",match.bom_row_id)} and (o.subject.kind!="bom_row" or o.bom_scope=="per_associated_occurrence"))
        # Compare only properties for which both current source sides supplied observations.
        cad_props={o.observation.property for o in applicable if o.subject.kind!="bom_row"}
        bom_props={o.observation.property for o in applicable if o.subject.kind=="bom_row"}
        applicable=tuple(o for o in applicable if o.observation.property in cad_props & bom_props)
        if applicable:
            comparisons.append(_compare(request,request_ref,match,applicable))
            associated_observations.update(o.observation.record_id for o in applicable)
    if len(identities)+len(matches)+len(canonical)+len(quantities)+len(observations)+len(comparisons)>request.max_records:
        raise ValueError("Matching record limit exceeded; no truncated complete result")
    coverage=MatchingCoverage(known_occurrences=len(occurrences),selected_occurrences=len(selected),upstream_compared_occurrences=len(by_occ),matched_occurrences=sum(m.status=="matched" for m in matches),
        unresolved_occurrences=sum(m.status!="matched" for m in matches),outside_scope_occurrence_ids=tuple(o.occurrence_id for o in occurrences if o.occurrence_id not in selected),
        missing_definition_occurrence_ids=tuple(o.occurrence_id for o in occurrences if o.definition_id is None),bom_rows_without_product_number=tuple(r.row_id for r in request.bom.rows if identity[("bom_row",r.row_id)].part_number is None),
        unused_definition_ids=tuple(sorted(set(definitions)-{o.definition_id for o in occurrences})),
        unassociated_property_subjects=tuple(dict.fromkeys(o.subject for o in observations if o.observation.record_id not in associated_observations)),source_inventory=request.structure.structure.coverage)
    return MatchingData(sources=tuple(source_map[k] for k in sorted(source_map)),identities=identities,upstream_input_json=_encoded(upstream_input),upstream_result_json=_encoded(raw),occurrences=tuple(matches),mappings=tuple(canonical),quantities=quantities,
        property_observations=observations,property_comparisons=tuple(comparisons),
        unassessed_properties=tuple(UnassessedProperty(observation=o.observation.as_reference(),subject=o.subject,
            reason="BOM row total retained without division or assignment to individual occurrences" if o.subject.kind=="bom_row" and o.bom_scope=="row_total" else
                "BOM property lacks explicit per-associated-occurrence meaning" if o.subject.kind=="bom_row" and o.bom_scope!="per_associated_occurrence" else
                "No resolved scoped association and counterpart property allowed a comparison") for o in observations if o.observation.record_id not in associated_observations),
        metadata_discrepancies=request.metadata.metadata.discrepancies if request.metadata else (),
        unmatched_bom_row_ids=tuple(r.row_id for r in request.bom.rows if r.row_id not in used),coverage=coverage)


def _quantity(request,row,matches,identity):
    scope=next((s for s in request.quantity_scopes if s.bom_row_id==row.row_id),None)
    selected=set(request.occurrence_ids) if request.occurrence_ids is not None else {o.occurrence_id for o in request.structure.structure.occurrences}
    count=sum(m.bom_row_id==row.row_id for m in matches)
    uncertain=[]
    row_numbers={e.value for e in identity[("bom_row",row.row_id)].evidence if e.field=="part_number"}
    for match in matches:
        if match.occurrence_id not in selected or match.status=="matched": continue
        claims={e.value for key in (("occurrence",match.occurrence_id),("definition",match.definition_id)) if key in identity for e in identity[key].evidence if e.field=="part_number"}
        if match.status=="not_assessed" or row.row_id in (*match.candidate_row_ids,*match.declared_row_ids) or not claims or not row_numbers or row_numbers & claims:
            uncertain.append(match.occurrence_id)
    issues=[];converted=None;expected=None
    if scope is None: issues.append("No explicit total-for-requested-population quantity declaration")
    if row.quantity.basis in {"per_parent","unresolved"}: issues.append("BOM basis is not a supported total; no hierarchy expansion or parent multiplier inferred")
    if not selected: issues.append("Empty requested population does not establish complete source inventory")
    if not row_numbers and count==0: issues.append("Unknown BOM product identity has no explicit occurrence association; absence of a supported product match is not a count mismatch")
    if row.quantity.value is None or row.quantity.unit is None: issues.append("Missing source quantity or unit")
    else:
        observation=measurements.MeasurementObservation(record_id=_id("bom-count-",bom_reference(request.bom),row.row_id),revision=request.revision,
            value=row.quantity.value,unit=row.quantity.unit,quantity_kind="count",attribution=measurements.MeasurementAttribution(subject_id=row.row_id,role="bom_quantity",purpose="physical_value",basis="Original BOM quantity before population comparison",sources=(bom_reference(request.bom),),evidence_status="declared"))
        converted=measurements.convert_measurement(measurements.ConversionRequest(record_id=observation.record_id+":pieces",revision=request.revision,observation=observation,target=measurements.QuantityTarget(quantity_kind="count",unit="piece")))
        if converted.quantity:
            value=converted.quantity.normalized.value
            if value>0 and value.is_integer(): expected=int(value)
            else: issues.append("Upstream count comparison supports positive integer pieces only; original zero/fractional quantity retained")
        else: issues.append("BOM quantity does not convert to piece count; original value and conversion issues retained")
    if uncertain: issues.append("Unresolved occurrence associations could affect this row's count")
    status="unresolved" if issues or expected is None else "balanced_in_declared_scope" if count==expected else "mismatch_in_declared_scope"
    return QuantityReconciliation(bom_row_id=row.row_id,original_quantity=row.quantity,scope=scope,conversion=converted,expected_instances=expected,
        known_matched_instances=count,unresolved_occurrence_ids=tuple(uncertain),status=status,difference=None if status=="unresolved" else count-expected,issues=tuple(issues))


def _compare(request,request_ref,match,originals):
    scope_id=_id("occurrence-bom-property-",request_ref,match.occurrence_id,match.bom_row_id)
    projected=tuple(o.observation.validated_replace(record_id=_id("scoped-comparison-observation-",scope_id,o.observation.as_reference()),owner_id=match.definition_id) for o in originals)
    sources={s.source_id:s for s in request.context.sources};refs={r.record_id:r for r in request.context.dependencies}
    for original,copy in zip(originals,projected,strict=True):
        for reference in (original.observation.as_reference(),copy.as_reference(),*(s.record for s in copy.sources),*match.evidence): _bind(refs,reference.record_id,reference,"property comparison evidence")
        for source in copy.sources: _bind(sources,source.binding.source_id,source.binding,"property comparison source")
    context=request.context.validated_replace(sources=tuple(sources.values()),dependencies=tuple(refs.values()))
    reconciled=requirements.reconcile_requirements(requirements.RequirementsRequest(record_id=scope_id,revision=request.revision,context=context,part_id=match.definition_id,
        part_revision=request.structure.revision,observations=projected))
    inherited=()
    if request.metadata:
        meta_ref=request.metadata.as_reference()
        compared_facts={s.locator for o in originals if o.subject.kind!="bom_row" for s in o.observation.sources if s.record==meta_ref}
        property_records={f.original for f in request.metadata.metadata.facts if f.fact_id in compared_facts}
        row_ids={r.row_id for r in request.bom.rows}
        inherited=tuple(d for d in request.metadata.metadata.discrepancies if property_records.intersection(d.cad_properties) and
            (not (targets:={o.owner_id for o in d.other_observations if o.owner_id in row_ids and any(s.kind=="bom" for s in o.sources)}) or match.bom_row_id in targets))
    states={r.status for r in reconciled.requirements}
    status="conflict" if inherited or "conflict" in states else "unresolved" if "unresolved" in states else "provisional" if "provisional" in states else "resolved"
    return PropertyComparison(record_id=scope_id,revision=request.revision,occurrence_id=match.occurrence_id,definition_id=match.definition_id,bom_row_id=match.bom_row_id,originals=originals,
        reconciliation=reconciled,inherited_discrepancies=inherited,status=status)


class MatchingResult(MatchingRecord):
    implementation_revision: Literal["wi-cad-bom-matcher-1"]=IMPLEMENTATION_REVISION
    request: MatchingRequest
    matching: MatchingData

    @model_validator(mode="after")
    def derived(self)->Self:
        if self.record_id!=self.request.record_id+":matches" or self.revision!=self.request.revision: raise ValueError("Matching result identity differs from request")
        if _encoded(self.matching)!=_encoded(_derive(self.request)): raise ValueError("Matching snapshot differs from source identities, mappings, quantities or property comparisons")
        return self

    def assert_current(self,request):
        if self.request.as_reference()!=MatchingRequest.model_validate(request).as_reference(): raise ValueError("Stale CAD/BOM matching snapshot")


@dataclass(frozen=True)
class MatchingPackage:
    result: MatchingResult
    structure: structure.StructuredAssembly
    metadata: metadata.MetadataPackage | None
    bom_originals: Mapping[str,bytes]

    def assert_current(self,request):
        reload_matching(self.result.model_dump_json(),request,self.structure,self.metadata,self.bom_originals)


def _parents(request,structured,metadata_package,bom_originals):
    if request.engine!=engine_stamp(): raise ValueError("Matching/comparison/unit/adapter implementation differs from requested version")
    if not isinstance(structured,structure.StructuredAssembly): raise ValueError("Matching requires an actual current structure package")
    current=structure.reload_assembly_structure(structured.result.model_dump_json(),request.structure.request,structured.source)
    if current.result.as_reference()!=request.structure.as_reference(): raise ValueError("Matching structure package differs from requested result")
    if (request.metadata is None)!=(metadata_package is None): raise ValueError("Metadata result and live package must both be present or absent")
    checked=None
    if metadata_package:
        checked=metadata.reload_cad_metadata(metadata_package.result.model_dump_json(),request.metadata.request,metadata_package.source)
        if checked.result.as_reference()!=request.metadata.as_reference(): raise ValueError("Matching metadata package differs from requested result")
    originals=dict(bom_originals)
    if set(originals)!={request.bom.source.source_id} or any(not isinstance(v,bytes) or sha256(v).hexdigest()!=request.bom.source.content_sha256 for v in originals.values()):
        raise ValueError("Prepared BOM source byte inventory/hash is stale")
    return current,checked,MappingProxyType(originals)


def build_matching(request:MatchingRequest,structured:structure.StructuredAssembly,metadata_package:metadata.MetadataPackage|None,bom_originals:Mapping[str,bytes])->MatchingPackage:
    request=MatchingRequest.model_validate(request)
    parents=_parents(request,structured,metadata_package,bom_originals)
    return MatchingPackage(MatchingResult(record_id=request.record_id+":matches",revision=request.revision,request=request,matching=_derive(request)),*parents)


def reload_matching(serialized:str|bytes,current_request:MatchingRequest,structured:structure.StructuredAssembly,metadata_package:metadata.MetadataPackage|None,bom_originals:Mapping[str,bytes])->MatchingPackage:
    result=MatchingResult.model_validate_json(serialized)
    result.assert_current(current_request)
    rebuilt=build_matching(current_request,structured,metadata_package,bom_originals)
    if rebuilt.result.as_reference()!=result.as_reference(): raise ValueError("Matching snapshot differs from current replay")
    return rebuilt


class SceneMatchingHandoff(MatchingRecord):
    matching_result: RecordReference
    structure_result: RecordReference
    prepared_bom: RecordReference
    matching: MatchingData
    consumer: Literal["Planning scene adapter"]="Planning scene adapter"
    authority: Literal["version_bound_associations_and_conflicts_not_a_planning_scene"]="version_bound_associations_and_conflicts_not_a_planning_scene"


def scene_matching_handoff(package:MatchingPackage,current_request:MatchingRequest)->SceneMatchingHandoff:
    result=reload_matching(package.result.model_dump_json(),current_request,package.structure,package.metadata,package.bom_originals).result
    return SceneMatchingHandoff(record_id=result.record_id+":scene",revision=result.revision,matching_result=result.as_reference(),structure_result=result.request.structure.as_reference(),
        prepared_bom=bom_reference(result.request.bom),matching=result.matching)


def owner_payload(package:MatchingPackage,current_request:MatchingRequest)->plan.OwnerPayload:
    handoff=scene_matching_handoff(package,current_request)
    return plan.OwnerPayload(record_id=handoff.record_id+":payload",revision=handoff.revision,owner_schema=handoff.schema_version,
        data_json=_encoded(handoff),evidence=(handoff.matching_result,handoff.structure_result,handoff.prepared_bom))
