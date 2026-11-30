"""4. Fastener identification: occurrence-scoped evidence, not hardware allocation."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import hypot
from pathlib import Path
import re
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_feature_recognition as features
import cad_metadata_pmi as metadata
from work_instruction.assembly_contracts import ContractContext, Quantity, RecordReference, SourceBinding, VersionedRecord
from work_instruction.contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "4. Fastener identification"
OWNER_ID = "cad_task_fasteners"
IMPLEMENTATION_REVISION = "wi-cad-fastener-recognition-1"
Category = Literal["bolt", "screw", "nut", "washer", "pin", "other_hardware"]
Meaning = Literal["category", "description", "nominal_size", "standard", "thread_designation", "thread_pitch", "thread_hand", "thread_class", "grade", "material", "fastener_length", "purchase_status", "unclassified"]
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
KEYS = {"fastener_type":"category", "hardware_type":"category", "part_type":"category",
    "description":"description", "part_description":"description", "nominal_size":"nominal_size", "nominal_diameter":"nominal_size",
    "standard":"standard", "hardware_standard":"standard", "thread":"thread_designation", "thread_designation":"thread_designation",
    "thread_pitch":"thread_pitch", "thread_hand":"thread_hand", "thread_class":"thread_class", "grade":"grade", "material_grade":"grade",
    "material":"material", "fastener_length":"fastener_length", "purchased":"purchase_status"}
DECLARED_CATEGORIES = {"bolt":"bolt", "screw":"screw", "nut":"nut", "washer":"washer", "pin":"pin", "dowel":"pin", "dowel pin":"pin",
    "rivet":"other_hardware", "stud":"other_hardware", "circlip":"other_hardware", "retaining ring":"other_hardware"}
# Conservative extension of the legacy joining proposal's whole-word role hints.
WORDS = {"bolt":r"bolts?", "screw":r"screws?", "nut":r"nuts?", "washer":r"washers?", "pin":r"(?:pins?|dowels?)"}
NON_HARDWARE_CONTEXTS = {
    "bolt":r"(?:bolts?)\s+(?:holes?|patterns?|circles?|bores?|locations?|cutters?)\b",
    "screw":r"(?:screws?)\s+(?:holes?|conveyors?|compressors?|drivers?|extruders?|threads?)\b",
    "nut":r"(?:nuts?)\s+(?:pockets?|holders?|plates?|crackers?|slots?)\b",
    "washer":r"(?:washers?)\s+(?:fluid|pump|machine|system)\b",
    "pin":r"(?:pins?|dowels?)\s+(?:holes?|bores?|locations?|patterns?|connectors?|numbers?)\b",
}


class FastenerRecord(VersionedRecord):
    schema_version: Literal["cad-fastener-recognition/1"] = "cad-fastener-recognition/1"


class FastenerSettings(ContractModel):
    policy: Literal["source-and-whole-solid-hypotheses/1"] = "source-and-whole-solid-hypotheses/1"
    geometry_comparison_tolerance_mm: Literal[0.00001] = 0.00001
    max_occurrences_evaluated: NonnegativeInteger = 100000
    max_records: PositiveInteger = 200000


class PropertyMeaning(ContractModel):
    fact_id: Identifier
    meaning: Meaning
    declared_category: Category | None = None
    source_class: Literal["cad_declared", "purchased_catalog_declared"] = "cad_declared"
    evidence: Refs

    @model_validator(mode="after")
    def meaning_of_override(self) -> Self:
        if self.declared_category is not None and self.meaning != "category":
            raise ValueError("Explicit category mapping needs category meaning")
        unique((e.record_id for e in self.evidence),"property meaning evidence")
        return self


class FastenerRequest(FastenerRecord):
    features: features.FeatureResult
    metadata: metadata.MetadataResult
    owner_sha256: Sha256
    settings: FastenerSettings = Field(default_factory=FastenerSettings)
    occurrence_ids: tuple[Identifier, ...] | None = None
    context: ContractContext | None = None
    property_meanings: tuple[PropertyMeaning, ...] = ()

    @model_validator(mode="after")
    def current(self) -> Self:
        adapter = self.features.request.catalog.request.structure.request.adapter
        if self.metadata.request.adapter.as_reference() != adapter.as_reference():
            raise ValueError("Fastener metadata must use the exact current catalogue/feature adapter")
        retained = self.features.request.catalog.request.metadata
        if retained is not None and retained.as_reference() != self.metadata.as_reference():
            raise ValueError("Fastener metadata contradicts retained catalogue metadata")
        bound_sources={};bound_references={}
        for context in (self.features.request.catalog.request.current_context,self.metadata.request.current_context):
            if context:
                for source in context.sources:
                    if source.source_id in bound_sources and bound_sources[source.source_id]!=source:
                        raise ValueError("Contradictory catalogue/metadata current source binding")
                    bound_sources[source.source_id]=source
                for reference in context.dependencies:
                    if reference.record_id in bound_references and bound_references[reference.record_id]!=reference:
                        raise ValueError("Contradictory catalogue/metadata current evidence binding")
                    bound_references[reference.record_id]=reference
        occurrences = {o.occurrence.occurrence_id for o in self.features.request.catalog.catalog.occurrences}
        if self.occurrence_ids is not None:
            unique(self.occurrence_ids,"fastener occurrence scope")
            if not set(self.occurrence_ids) <= occurrences:
                raise ValueError("Unknown fastener occurrence")
        unique((p.fact_id for p in self.property_meanings),"property meaning mappings")
        facts = {f.fact_id:f for f in self.metadata.metadata.facts}
        if self.property_meanings and self.context is None:
            raise ValueError("Property meaning/provenance mappings require current evidence context")
        references = {r.record_id:r for r in self.context.dependencies} if self.context else {}
        if self.context:
            for result in (self.features,self.metadata):
                if references.get(result.record_id) != result.as_reference():
                    raise ValueError("Current context must bind exact feature and metadata results")
            sources = {s.source_id:s for s in self.context.sources}
            for source in adapter.request.intake.request.context.sources:
                if sources.get(source.source_id) != source:
                    raise ValueError("Current fastener CAD source is missing or stale")
            for context in (self.features.request.catalog.request.current_context,self.metadata.request.current_context):
                if context:
                    for source in context.sources:
                        if source.source_id in sources and sources[source.source_id] != source:
                            raise ValueError("Contradictory current source binding")
                    for reference in context.dependencies:
                        if reference.record_id in references and references[reference.record_id] != reference:
                            raise ValueError("Contradictory current evidence binding")
        for mapping in self.property_meanings:
            if mapping.fact_id not in facts or any(references.get(r.record_id) != r for r in mapping.evidence):
                raise ValueError("Missing/stale property or meaning/provenance evidence")
            if facts[mapping.fact_id].representation not in {"metadata","semantic_pmi"} and (
                    mapping.declared_category is not None or mapping.source_class=="purchased_catalog_declared"):
                raise ValueError("Graphical/history data cannot be promoted to a semantic or purchased category declaration")
        return self


def owner_stamp() -> str:
    return sha256(Path(__file__).read_bytes()).hexdigest()


class IdentityEvidence(ContractModel):
    evidence_id: Identifier
    source_record: RecordReference
    source: SourceBinding | None
    locator: Text
    basis: Literal["cad_metadata", "semantic_pmi", "graphical_annotation", "feature_history", "bom_description", "display_label", "measured_geometry"]
    role: Text
    value: Text | Quantity | None
    categories: tuple[Category, ...]
    strength: Literal["source_declared", "text_hypothesis", "weak_hint", "annotation_only", "geometry_compatible", "not_identity_evidence"]
    association_status: Literal["matched", "ambiguous", "conflicting"] | None = None
    source_class: Literal["cad_declared", "purchased_catalog_declared", "not_established"] = "not_established"
    classification_evidence: tuple[RecordReference, ...] = ()
    feature_ids: tuple[Identifier, ...] = ()
    detail: Text


class SpecificationEvidence(ContractModel):
    meaning: Text
    value: Text | Quantity
    evidence_id: Identifier
    usability: Literal["source_declared", "mention_only", "annotation_only"]
    interpretation: Literal["retained_source_value_not_engineering_validation"] = "retained_source_value_not_engineering_validation"


class SpecificationAlternatives(ContractModel):
    meaning: Text
    evidence_ids: tuple[Identifier, ...]
    assessment: Literal["distinct_source_values_not_reconciled"] = "distinct_source_values_not_reconciled"


class MeasuredFeature(ContractModel):
    feature_id: Identifier
    native_id: Identifier
    kind: Text
    status: Text
    dimensions: tuple[features.Dimension, ...]


class GeometryCompatibility(ContractModel):
    definition_id: Identifier | None
    status: Literal["qualified_form", "no_supported_whole_form", "unavailable"]
    form: Literal["plain_cylinder", "annular_cylinder", "hex_head_and_shank"] | None
    categories: tuple[Category, ...]
    feature_ids: tuple[Identifier, ...]
    nonhardware_alternatives: tuple[Text, ...]
    measured_features: tuple[MeasuredFeature, ...]
    unresolved_feature_ids: tuple[Identifier, ...]
    detail: Text


class FastenerCandidate(ContractModel):
    category: Category
    confidence: Literal["source_declared", "geometry_corroborated_hypothesis", "text_hypothesis", "weak_hint", "geometry_compatible"]
    evidence_ids: tuple[Identifier, ...]
    rationale: Text
    authority: Literal["candidate_not_engineering_approval"] = "candidate_not_engineering_approval"


class OccurrenceFasteners(FastenerRecord):
    request: RecordReference
    occurrence_id: Identifier
    definition_id: Identifier | None
    configuration_state: Literal["active", "suppressed", "unresolved"]
    status: Literal["candidate", "ambiguous", "unclassified", "unassessed"]
    candidates: tuple[FastenerCandidate, ...]
    evidence: tuple[IdentityEvidence, ...]
    specifications: tuple[SpecificationEvidence, ...]
    specification_alternatives: tuple[SpecificationAlternatives, ...]
    geometry: GeometryCompatibility
    metadata_discrepancy_ids: tuple[Identifier, ...]
    ambiguities: tuple[Text, ...]
    issues: tuple[Text, ...]
    nominal_from_geometry: Literal[False] = False
    engagement_or_joint: Literal["not_assessed"] = "not_assessed"


class FastenerCoverage(ContractModel):
    selected_occurrences: NonnegativeInteger
    evaluated_occurrences: NonnegativeInteger
    unassessed_occurrences: NonnegativeInteger
    candidate_occurrences: NonnegativeInteger
    ambiguous_occurrences: NonnegativeInteger
    unclassified_occurrences: NonnegativeInteger
    qualified_geometry_definitions: NonnegativeInteger
    unassociated_bom_row_ids: tuple[Identifier, ...]
    bom_only_row_ids: tuple[Identifier, ...]
    metadata_coverage: metadata.MetadataCoverage
    complete_hardware_identification: Literal[False] = False


LIMITATIONS = (
    "Every output belongs to a retained physical occurrence. BOM quantity never creates or multiplies CAD fasteners.",
    "Source declarations, mapped BOM hypotheses, display labels, graphical annotations and measured geometry retain separate evidence strength.",
    "Matched descriptions are lexical hypotheses; ambiguous/conflicting BOM mappings cannot be repaired or upgraded by shape agreement.",
    "Whole-cylinder, annular and qualified head/shank forms support compatibility only: shaft/rod, spacer/bushing and headed-component alternatives remain possible.",
    "Measured diameters/extents are not nominal fastener/thread sizes. No pitch, thread class/hand, grade, hardware standard or torque is inferred from geometry or a bare M6 token.",
    "Standard/size strings are source mentions, not conformance or suitability checks. Distinct supplied values remain unreconciled alternatives.",
    "Confidence is a deterministic evidence policy, not calibrated probability. No engagement, joint allocation, joining method, hardware release or execution approval.",
)


class FastenerData(ContractModel):
    occurrences: tuple[OccurrenceFasteners, ...]
    coverage: FastenerCoverage
    limitations: tuple[Text, ...] = LIMITATIONS


def _text_categories(text):
    normalized = re.sub(r"[_-]+"," ",text.casefold())
    result=[]
    for category,pattern in WORDS.items():
        usable=re.sub(r"\b"+NON_HARDWARE_CONTEXTS[category]," ",normalized)
        # Explicit local negations stay weak/unclassified rather than positive identity cues.
        usable=re.sub(r"\b(?:no|not|without)\s+(?:a\s+|an\s+)?"+pattern+r"\b"," ",usable)
        if re.search(r"\b"+pattern+r"\b",usable):
            result.append(category)
    return tuple(result)


def _cross(a,b):
    return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])


def _geometry(definition,tolerance):
    base=dict(definition_id=definition.definition_id if definition else None,form=None,categories=(),feature_ids=(),nonhardware_alternatives=(),measured_features=(),unresolved_feature_ids=())
    if definition is None or not definition.geometry_json or definition.status=="unavailable":
        return GeometryCompatibility(**base,status="unavailable",detail="No current recognized geometry for this definition")
    measured=tuple(MeasuredFeature(feature_id=f.feature_id,native_id=f.native_id,kind=f.kind,status=f.status,dimensions=f.dimensions) for f in definition.features)
    base.update(measured_features=measured,unresolved_feature_ids=tuple(f.feature_id for f in definition.features if f.status!="recognized"))
    geometry=features._json(definition.geometry_json)
    fallback=GeometryCompatibility(**base,status="no_supported_whole_form",detail="No supported whole-solid hardware form established; component role remains unknown")
    if geometry.get("geometry_class")!="solid" or not geometry.get("valid") or geometry.get("solid_count")!=1:
        return fallback
    rows={f.feature_id:features._json(f.observations_json) for f in definition.features if f.status=="recognized"}
    cylinders=[f for f in definition.features if f.feature_id in rows and f.kind=="external_cylinder" and rows[f.feature_id].get("form")=="complete_external_cylinder"]
    holes=[f for f in definition.features if f.feature_id in rows and f.family=="hole"]
    heads=[f for f in definition.features if f.feature_id in rows and f.kind=="hex_head"]
    faces=geometry.get("faces",[])
    surface_counts=Counter(f["surface"] for f in faces)
    if len(cylinders)==1 and not holes and not heads and len(faces)==3 and surface_counts=={"PLANE":2,"CYLINDER":1}:
        base.update(form="plain_cylinder",categories=("pin",),feature_ids=(cylinders[0].feature_id,),nonhardware_alternatives=("shaft","rod","ordinary cylindrical component"))
        return GeometryCompatibility(**base,status="qualified_form",detail="Complete single solid cylindrical form; pin purpose and all thread specifications remain unknown")
    if len(cylinders)==len(holes)==1 and not heads and len(faces)==4 and surface_counts=={"PLANE":2,"CYLINDER":2}:
        outer,inner=rows[cylinders[0].feature_id],rows[holes[0].feature_id]
        axis_a,axis_b=outer.get("axis_direction"),inner.get("axis_direction")
        origin_a,origin_b=outer.get("axis_origin_mm"),inner.get("axis_origin_mm")
        if (inner.get("classification")=="through" and axis_a and axis_b and origin_a and origin_b
                and hypot(*_cross(axis_a,axis_b))<=1e-7
                and hypot(*_cross(tuple(b-a for a,b in zip(origin_a,origin_b)),axis_a))<=tolerance
                and abs(inner.get("depth_mm",float("inf"))-outer.get("axial_extent_mm",0.))<=tolerance):
            base.update(form="annular_cylinder",categories=("washer",),feature_ids=(cylinders[0].feature_id,holes[0].feature_id),nonhardware_alternatives=("spacer","bushing","annular component"))
            return GeometryCompatibility(**base,status="qualified_form",detail="Complete single solid coaxial annular form; no thickness rule or washer/thread/standard identity inferred")
    if len(heads)==len(cylinders)==1 and not holes and len(faces)==10 and surface_counts=={"PLANE":9,"CYLINDER":1}:
        head=rows[heads[0].feature_id]
        cylinder=cylinders[0]
        expected=set(head["face_ids"])|{head["base_face_id"],head["shank_face_id"]}
        remainder=[f for f in faces if f["id"] not in expected]
        if head["shank_face_id"] in cylinder.face_ids and len(remainder)==1 and remainder[0]["surface"]=="PLANE" and remainder[0]["wire_count"]==1:
            base.update(form="hex_head_and_shank",categories=("bolt","screw"),feature_ids=(heads[0].feature_id,cylinder.feature_id),nonhardware_alternatives=("headed shaft","other headed component"))
            return GeometryCompatibility(**base,status="qualified_form",detail="Qualified regular hex head and complete shank; geometry does not distinguish bolt from screw or establish thread")
    return fallback


def _evidence(reference,source,locator,basis,role,value,categories,strength,detail,**extra):
    key=[reference.model_dump(mode="json"),locator,basis,role,value.model_dump(mode="json") if isinstance(value,Quantity) else value]
    return IdentityEvidence(evidence_id="fastener-evidence-"+sha256(canonical_json_bytes(key)).hexdigest(),source_record=reference,
        source=source,locator=locator,basis=basis,role=role,value=value,categories=categories,strength=strength,detail=detail,**extra)


def _specification_mentions(evidence):
    if not isinstance(evidence.value,str):
        return ()
    usability="annotation_only" if evidence.strength=="annotation_only" else "mention_only"
    found=[]
    for match in re.finditer(r"(?<!\w)(?:ISO|DIN|ANSI|ASME|BS|JIS)\s+[A-Z0-9][A-Z0-9./:\-]*",evidence.value,re.I):
        found.append(SpecificationEvidence(meaning="standard_reference_text",value=match.group(),evidence_id=evidence.evidence_id,usability=usability))
    for match in re.finditer(r"(?<!\w)M\d+(?:[.,]\d+)?(?:\s*[x×]\s*\d+(?:[.,]\d+)?)?",evidence.value):
        found.append(SpecificationEvidence(meaning="size_or_thread_text",value=match.group(),evidence_id=evidence.evidence_id,usability=usability))
    return tuple(found)


def _property_evidence(fact,mapping,reference):
    prop=fact.original
    meaning=mapping.meaning if mapping else KEYS.get(prop.name, fact.category if fact.category in {"material","grade"} else "thread_designation" if fact.category=="thread" else "unclassified")
    semantic=fact.representation in {"metadata","semantic_pmi","material_assignments"}
    basis={"metadata":"cad_metadata","semantic_pmi":"semantic_pmi","material_assignments":"cad_metadata","graphical_annotations":"graphical_annotation","feature_history":"feature_history"}[fact.representation]
    value=prop.value
    category= mapping.declared_category if mapping and mapping.declared_category else DECLARED_CATEGORIES.get(value.strip().casefold()) if meaning=="category" and isinstance(value,str) else None
    if meaning=="category" and semantic and category:
        categories=(category,);strength="source_declared"
    else:
        categories=_text_categories(value) if isinstance(value,str) and meaning in {"category","description","unclassified"} else ()
        strength="annotation_only" if not semantic else "text_hypothesis" if categories else "not_identity_evidence"
    evidence=_evidence(reference,prop.subject.source,fact.fact_id,basis,meaning,value,categories,strength,
        "Original source property; category/meaning does not establish purchased provenance, engineering truth or nominal measurements from shape",
        source_class=mapping.source_class if mapping else "cad_declared" if semantic else "not_established",
        classification_evidence=mapping.evidence if mapping else ())
    specs=[]
    if meaning not in {"category","description","unclassified"}:
        specs.append(SpecificationEvidence(meaning=meaning,value=value,evidence_id=evidence.evidence_id,usability="source_declared" if semantic else "annotation_only"))
    specs.extend(_specification_mentions(evidence))
    return evidence,tuple(specs)


def _derive(request):
    catalogue=request.features.request.catalog
    occurrences={o.occurrence.occurrence_id:o for o in catalogue.catalog.occurrences}
    selected=tuple(sorted(request.occurrence_ids if request.occurrence_ids is not None else occurrences))
    definitions={d.definition.definition_id:d for d in catalogue.catalog.definitions}
    geometries={d.definition_id:d for d in request.features.features.definitions}
    used_definitions={occurrences[i].occurrence.definition_id for i in selected}
    geometry={key:_geometry(geometries.get(key),request.settings.geometry_comparison_tolerance_mm) for key in used_definitions}
    mappings={m.fact_id:m for m in request.property_meanings}
    facts=defaultdict(list)
    for fact in request.metadata.metadata.facts:
        facts[fact.original.subject.identity()].append(fact)
    mref=request.metadata.as_reference();cref=catalogue.as_reference();fref=request.features.as_reference();ref=request.as_reference()
    sources={s.source_id:s for s in catalogue.request.current_context.sources} if catalogue.request.current_context else {}
    property_cache={fact.fact_id:_property_evidence(fact,mappings.get(fact.fact_id),mref) for fact in request.metadata.metadata.facts}
    records=[]
    for index,occurrence_id in enumerate(selected):
        entry=occurrences[occurrence_id];occurrence=entry.occurrence
        geom=geometry[occurrence.definition_id]
        base=dict(record_id="cad-fastener-"+sha256(canonical_json_bytes([ref.model_dump(mode="json"),occurrence_id])).hexdigest(),revision=request.revision,
            request=ref,occurrence_id=occurrence_id,definition_id=occurrence.definition_id,configuration_state=occurrence.effective_configuration_state,geometry=geom)
        if index>=request.settings.max_occurrences_evaluated:
            records.append(OccurrenceFasteners(**base,status="unassessed",candidates=(),evidence=(),specifications=(),specification_alternatives=(),metadata_discrepancy_ids=(),ambiguities=(),issues=("Occurrence identification budget exhausted; no category assessment performed",)))
            continue
        subjects=[occurrence.source]
        definition=definitions.get(occurrence.definition_id)
        if definition:subjects.append(definition.definition.source)
        evidence=[];specifications=[];issues=[];ambiguities=[]
        for subject in subjects:
            for fact in facts[subject.identity()]:
                ev,specs=property_cache[fact.fact_id]
                evidence.append(ev);specifications.extend(specs)
        for description in entry.bom_descriptions:
            ev=_evidence(cref,sources[description.source_id],"BOM row: "+description.row_id,"bom_description","description",description.text,
                _text_categories(description.text),"text_hypothesis" if description.association_status=="matched" else "weak_hint",
                "Existing occurrence-to-row mapping retained; description is a lexical hypothesis, not a hardware specification parser",
                association_status=description.association_status)
            evidence.append(ev);specifications.extend(_specification_mentions(ev))
        for name,subject,label in ((entry.original_name,occurrence.source,"occurrence label"),(definition.original_name if definition else None,definition.definition.source if definition else None,"definition label")):
            if name:
                evidence.append(_evidence(cref,subject.source,label+": "+subject.entity_id,"display_label","display_name",name,_text_categories(name),"weak_hint",
                    "Display label provenance unspecified; never an identity or engineering declaration"))
        if geom.status=="qualified_form":
            evidence.append(_evidence(fref,None,"definition: "+str(occurrence.definition_id),"measured_geometry","whole_form",geom.form,geom.categories,"geometry_compatible",geom.detail,feature_ids=geom.feature_ids))
        source_categories={category for ev in evidence if ev.basis!="measured_geometry" for category in ev.categories}
        declared_unknown=any(ev.role=="category" and ev.basis in {"cad_metadata","semantic_pmi"} and not ev.categories for ev in evidence)
        candidates=sorted(source_categories or (() if declared_unknown else geom.categories))
        results=[]
        for category in candidates:
            support=[ev for ev in evidence if category in ev.categories]
            declared=[ev for ev in support if ev.strength=="source_declared"]
            textual=[ev for ev in support if ev.strength=="text_hypothesis"]
            if declared:
                confidence="source_declared";rationale="Exact source category declaration retained; no physical approval or authoritative source winner"
            elif textual and category in geom.categories:
                confidence="geometry_corroborated_hypothesis";rationale="Scoped unambiguous source text and whole-form geometry are compatible; purpose/thread/standard remain unverified"
            elif textual:
                confidence="text_hypothesis";rationale="Source text suggests a category; whole-form geometry does not establish it"
            elif any(ev.basis!="measured_geometry" for ev in support):
                confidence="weak_hint";rationale="Only annotation/display or unresolved association hints; shape agreement cannot repair the source association"
            else:
                confidence="geometry_compatible";rationale="Geometry supports a compatible form only, with nonhardware alternatives"
            results.append(FastenerCandidate(category=category,confidence=confidence,evidence_ids=tuple(ev.evidence_id for ev in support),rationale=rationale))
        if len(source_categories)>1:
            ambiguities.append("Competing source category cues retained; no source winner selected")
        if len(candidates)>1 and not source_categories:
            ambiguities.append("Measured geometry cannot distinguish the candidate hardware categories")
        if source_categories and geom.categories and not source_categories.intersection(geom.categories):
            ambiguities.append("Source category and measured whole-form hypotheses differ; source simplification or identity remains unresolved")
        if entry.bom_mapping and entry.bom_mapping.status in {"ambiguous","conflicting"}:
            ambiguities.append("BOM-to-occurrence association remains "+entry.bom_mapping.status)
        if geom.status=="unavailable":issues.append("Feature geometry unavailable; source evidence retained independently")
        elif source_categories and not geom.categories:issues.append("Measured geometry supplies no supported whole-form corroboration")
        if declared_unknown:issues.append("Source declares a category outside supported vocabulary; original value retained")
        if occurrence.effective_configuration_state!="active":issues.append("Occurrence is suppressed or configuration-unresolved; identification does not authorize active use")
        grouped=defaultdict(list)
        for spec in specifications:
            if spec.usability=="source_declared":grouped[spec.meaning].append(spec)
        alternatives=[]
        for meaning,items in sorted(grouped.items()):
            values={canonical_json_bytes(item.value.model_dump(mode="json") if isinstance(item.value,Quantity) else item.value) for item in items}
            if len(values)>1:
                alternatives.append(SpecificationAlternatives(meaning=meaning,evidence_ids=tuple(dict.fromkeys(item.evidence_id for item in items))))
                ambiguities.append("Distinct supplied "+meaning+" values retained without equivalence or source-priority judgment")
        identities={s.identity() for s in subjects}
        discrepancies=tuple(d.discrepancy_id for d in request.metadata.request.discrepancies if d.subject.identity() in identities)
        if discrepancies:ambiguities.append("Supplied CAD/other-source metadata discrepancy remains unresolved")
        status="ambiguous" if ambiguities else "candidate" if results else "unclassified"
        records.append(OccurrenceFasteners(**base,status=status,candidates=tuple(results),evidence=tuple(evidence),specifications=tuple(specifications),
            specification_alternatives=tuple(alternatives),metadata_discrepancy_ids=discrepancies,ambiguities=tuple(ambiguities),issues=tuple(issues)))
    if sum(1+len(r.evidence)+len(r.specifications)+len(r.candidates) for r in records)>request.settings.max_records:
        raise ValueError("Fastener record budget exceeded; no silent truncation")
    counts=Counter(r.status for r in records)
    bom_only=tuple(sorted({row for m in catalogue.catalog.bom_mappings if m.status=="bom_only" for row in m.bom_row_ids}))
    coverage=FastenerCoverage(selected_occurrences=len(records),evaluated_occurrences=len(records)-counts["unassessed"],unassessed_occurrences=counts["unassessed"],
        candidate_occurrences=counts["candidate"],ambiguous_occurrences=counts["ambiguous"],unclassified_occurrences=counts["unclassified"],
        qualified_geometry_definitions=sum(g.status=="qualified_form" for g in geometry.values()),unassociated_bom_row_ids=catalogue.catalog.coverage.unassociated_bom_row_ids,
        bom_only_row_ids=bom_only,metadata_coverage=request.metadata.metadata.coverage)
    return FastenerData(occurrences=tuple(records),coverage=coverage)


class FastenerResult(FastenerRecord):
    implementation_revision: Literal["wi-cad-fastener-recognition-1"] = IMPLEMENTATION_REVISION
    request: FastenerRequest
    fasteners: FastenerData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id!=self.request.record_id+":fasteners" or self.revision!=self.request.revision:
            raise ValueError("Fastener result identity differs from its request")
        if canonical_json_bytes(self.fasteners.model_dump(mode="json"))!=canonical_json_bytes(_derive(self.request).model_dump(mode="json")):
            raise ValueError("Fastener snapshot differs from scoped evidence, geometry, confidence or coverage")
        return self

    def assert_current(self,request: FastenerRequest) -> None:
        if self.request.as_reference()!=FastenerRequest.model_validate(request).as_reference():
            raise ValueError("Stale fastener sources, mappings, metadata, features, settings or policy")


@dataclass(frozen=True)
class FastenerPackage:
    result: FastenerResult
    features: features.FeaturePackage
    metadata: metadata.MetadataPackage

    def assert_current(self,request: FastenerRequest) -> None:
        reload_fastener_identification(self.result.model_dump_json(),request,self.features,self.metadata)


def _parents(request,feature_package,metadata_package):
    current=features.reload_part_features(feature_package.result.model_dump_json(),request.features.request,feature_package.catalog)
    if current.result.as_reference()!=request.features.as_reference():
        raise ValueError("Fastener feature package differs from requested result")
    properties=metadata.reload_cad_metadata(metadata_package.result.model_dump_json(),request.metadata.request,current.catalog.structure.source)
    if properties.result.as_reference()!=request.metadata.as_reference():
        raise ValueError("Fastener metadata package differs from requested result")
    if owner_stamp()!=request.owner_sha256:
        raise ValueError("Fastener policy code differs from the current requested owner")
    return current,properties


def identify_fasteners(request: FastenerRequest,feature_package: features.FeaturePackage,metadata_package: metadata.MetadataPackage) -> FastenerPackage:
    request=FastenerRequest.model_validate(request)
    current,properties=_parents(request,feature_package,metadata_package)
    return FastenerPackage(FastenerResult(record_id=request.record_id+":fasteners",revision=request.revision,request=request,fasteners=_derive(request)),current,properties)


def reload_fastener_identification(serialized: str | bytes,current_request: FastenerRequest,feature_package: features.FeaturePackage,metadata_package: metadata.MetadataPackage) -> FastenerPackage:
    result=FastenerResult.model_validate_json(serialized)
    result.assert_current(current_request)
    parents=_parents(current_request,feature_package,metadata_package)
    return FastenerPackage(result,*parents)
