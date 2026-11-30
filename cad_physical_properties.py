"""6. Units, dimensions and mass: attributed physical properties, no suitability claims."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations, product
from math import fsum, isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_assembly_structure as structure
import cad_feature_recognition as features
import cad_intake_validation as intake
import cad_metadata_pmi as metadata
import universal_cad_interpreter as interpreter
from work_instruction import assembly_measurements as units
from work_instruction.assembly_contracts import ContractContext, Quantity, RecordReference, RigidPose, SourceBinding, VersionedRecord
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "6. Units, dimensions and mass"
OWNER_ID = "cad_task_properties"
IMPLEMENTATION_REVISION = "wi-cad-physical-properties-1"
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3, max_length=3)]
Matrix = Annotated[tuple[FiniteNumber, ...], Field(min_length=9, max_length=9)]
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class PropertyRecord(VersionedRecord):
    schema_version: Literal["cad-physical-properties/1"] = "cad-physical-properties/1"


class PropertyEngine(ContractModel):
    geometry: features.EngineStamp
    owner_sha256: Sha256
    measurement_code: tuple[features.CodeBinding, ...]
    pint_version: Text


def engine_stamp() -> PropertyEngine:
    import pint
    from backend.app.core import measurements
    modules = (units, measurements)
    return PropertyEngine(geometry=features.engine_stamp(),owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        measurement_code=tuple(features.CodeBinding(module=m.__name__,sha256=sha256(Path(m.__file__).read_bytes()).hexdigest()) for m in modules),
        pint_version=pint.__version__)


class PropertySettings(ContractModel):
    policy: Literal["sourced-mass-explicit-distribution/1"] = "sourced-mass-explicit-distribution/1"
    max_definitions_evaluated: NonnegativeInteger = 100000
    max_solid_pairs_checked: NonnegativeInteger = 10000
    max_records: PositiveInteger = 200000
    # Numerical integration/roundoff policy, not a fit or manufacturing tolerance.
    volume_roundoff_mm3: Annotated[FiniteNumber, Field(gt=0)] = 0.00000001
    relative_roundoff: Annotated[FiniteNumber, Field(gt=0, le=0.00000001)] = 0.000000000001


class Subject(ContractModel):
    kind: Literal["definition", "occurrence"]
    target_id: Identifier


class PhysicalDeclaration(ContractModel):
    subject: Subject
    observation: units.MeasurementObservation

    @model_validator(mode="after")
    def scope(self) -> Self:
        if self.observation.quantity_kind not in {"mass", "density"}:
            raise ValueError("Physical declaration must explicitly mean mass or density")
        if self.observation.attribution.subject_id != self.subject.target_id or self.observation.attribution.purpose != "physical_value":
            raise ValueError("Declaration attribution must identify its exact physical subject")
        return self


class UniformDistribution(ContractModel):
    subject: Subject
    basis: Literal["uniform_over_current_solid_volume"] = "uniform_over_current_solid_volume"
    evidence: Refs
    statement: Text


class HierarchyOwnership(ContractModel):
    occurrence_id: Identifier
    role: Literal["hierarchy_container_only", "inclusive_subassembly"]
    evidence: Refs
    statement: Text


class PropertyRequest(PropertyRecord):
    # The existing feature package supplies executed universal-interpreter geometry,
    # catalogue and explicit geometry placements; no feature-role inference is added.
    features: features.FeatureResult
    metadata: metadata.MetadataResult
    engine: PropertyEngine
    settings: PropertySettings = Field(default_factory=PropertySettings)
    context: ContractContext | None = None
    declarations: tuple[PhysicalDeclaration, ...] = ()
    distributions: tuple[UniformDistribution, ...] = ()
    hierarchy_ownership: tuple[HierarchyOwnership, ...] = ()
    gravity: units.MeasurementObservation | None = None
    occurrence_ids: tuple[Identifier, ...] | None = None

    @model_validator(mode="after")
    def current(self) -> Self:
        catalog = self.features.request.catalog
        adapter = catalog.request.structure.request.adapter
        if self.metadata.request.adapter.as_reference() != adapter.as_reference():
            raise ValueError("Physical metadata must bind the exact current geometry/catalogue adapter")
        if catalog.request.metadata is not None and catalog.request.metadata.as_reference() != self.metadata.as_reference():
            raise ValueError("Physical metadata contradicts retained catalogue metadata")
        if self.engine.geometry != self.features.request.engine:
            raise ValueError("Physical property engine differs from executed geometry engine")
        occurrences = {o.occurrence.occurrence_id:o.occurrence for o in catalog.catalog.occurrences}
        definitions = {d.definition.definition_id for d in catalog.catalog.definitions}
        scope = set(self.occurrence_ids) if self.occurrence_ids is not None else set(occurrences)
        if self.occurrence_ids is not None:
            unique(self.occurrence_ids,"physical occurrence scope")
            if not scope <= occurrences.keys(): raise ValueError("Unknown physical occurrence")
        unique((d.observation.record_id for d in self.declarations),"physical observations")
        unique(((d.subject.kind,d.subject.target_id) for d in self.distributions),"distribution subjects")
        unique((o.occurrence_id for o in self.hierarchy_ownership),"hierarchy ownership")
        extra = [*(d.observation for d in self.declarations), *self.distributions, *self.hierarchy_ownership]
        if self.gravity is not None: extra.append(self.gravity)
        if extra and self.context is None:
            raise ValueError("Physical declarations/assumptions/gravity require current evidence context")
        refs = {r.record_id:r for r in self.context.dependencies} if self.context else {}
        sources, all_refs = {}, {}
        for context in (catalog.request.current_context,self.metadata.request.current_context,self.context):
            if context:
                for source in context.sources:
                    if source.source_id in sources and sources[source.source_id] != source: raise ValueError("Contradictory physical source binding")
                    sources[source.source_id] = source
                for ref in context.dependencies:
                    if ref.record_id in all_refs and all_refs[ref.record_id] != ref: raise ValueError("Contradictory physical evidence binding")
                    all_refs[ref.record_id] = ref
        if self.context:
            for parent in (self.features,self.metadata):
                if refs.get(parent.record_id) != parent.as_reference(): raise ValueError("Current context lacks exact physical geometry/metadata parents")
            supplied_sources = {s.source_id:s for s in self.context.sources}
            for source in adapter.request.intake.request.context.sources:
                if supplied_sources.get(source.source_id) != source: raise ValueError("Missing/stale physical CAD source")
        for item in extra:
            evidence = (item.as_reference(),*item.attribution.sources,*((item.attribution.verification_report,) if item.attribution.verification_report else ())) if isinstance(item,units.MeasurementObservation) else item.evidence
            if any(refs.get(r.record_id) != r for r in evidence): raise ValueError("Missing/stale physical observation or assumption evidence")
        for item in (*self.declarations,*self.distributions):
            valid = definitions if item.subject.kind == "definition" else occurrences
            if item.subject.target_id not in valid: raise ValueError("Unknown physical declaration/distribution subject")
        ownership = {o.occurrence_id:o for o in self.hierarchy_ownership}
        for oid, entry in ownership.items():
            if oid not in scope: raise ValueError("Hierarchy ownership is outside requested population")
            if entry.role == "inclusive_subassembly" and not _descendants(oid,occurrences) <= scope:
                raise ValueError("Inclusive subassembly must retain its complete descendant population")
            ancestor = occurrences[oid].parent_occurrence_id
            while ancestor in occurrences:
                if ancestor in ownership and ownership[ancestor].role == "inclusive_subassembly":
                    raise ValueError("Overlapping ancestor/descendant ownership declarations")
                ancestor = occurrences[ancestor].parent_occurrence_id
        if self.gravity:
            if (self.gravity.quantity_kind != "acceleration" or self.gravity.attribution.purpose != "physical_value"
                    or self.gravity.attribution.subject_id != catalog.request.structure.request.world_frame_id):
                raise ValueError("Gravity must be explicit acceleration attributed to the current world frame")
        return self


class Bounds(ContractModel):
    frame_id: Identifier
    minimum_mm: Vector
    maximum_mm: Vector
    size_mm: Vector
    basis: Literal["kernel_local_axis_aligned", "transformed_local_box_conservative", "union_of_positioned_local_boxes"]


class OrientedEnvelope(ContractModel):
    local_box: Bounds
    world_geometry_pose: RigidPose
    world_corners_mm: Annotated[tuple[Vector, ...], Field(min_length=8,max_length=8)]
    interpretation: Literal["positioned_local_box_not_minimum_volume_or_exact_world_shape_bounds"] = "positioned_local_box_not_minimum_volume_or_exact_world_shape_bounds"


class KernelProperties(ContractModel):
    definition_id: Identifier
    feature_geometry: RecordReference
    status: Literal["measured", "geometry_only", "unavailable", "failed", "budget_exhausted"]
    local_bounds: Bounds | None
    volume_mm3: Annotated[FiniteNumber, Field(gt=0)] | None
    centroid_mm: Vector | None
    central_geometric_inertia_mm5: Matrix | None
    solid_count: NonnegativeInteger
    checked_solid_pairs: NonnegativeInteger
    total_solid_pairs: NonnegativeInteger
    issues: tuple[Text, ...]


class KernelReport(ContractModel):
    definitions: tuple[KernelProperties, ...]
    input_imports: NonnegativeInteger
    definition_registries_checked: NonnegativeInteger


class PhysicalEvidence(ContractModel):
    observation: units.MeasurementObservation
    conversion: units.ConversionResult
    metadata_fact_id: Identifier | None
    metadata_discrepancies: tuple[metadata.SuppliedDiscrepancy, ...]
    usable: bool
    issues: tuple[Text, ...]


class CentreOfMass(ContractModel):
    frame_id: Identifier
    coordinates_mm: Vector


class InertiaTensor(ContractModel):
    frame_id: Identifier
    about_centre_mm: Vector
    matrix: Matrix
    unit: Literal["kg*m**2"] = "kg*m**2"
    basis: Literal["central_mass_inertia_tensor"] = "central_mass_inertia_tensor"


class PropertyValues(ContractModel):
    evidence: tuple[PhysicalEvidence, ...]
    material_fact_ids: tuple[Identifier, ...]
    density: Quantity | None
    sourced_mass: Quantity | None
    volume_density_calculation: units.ArithmeticResult | None
    mass: Quantity | None
    mass_basis: Literal["source_declared", "volume_times_declared_density", "unresolved"]
    weight_calculation: units.ArithmeticResult | None
    distribution: tuple[UniformDistribution, ...]
    local_centre_of_mass: CentreOfMass | None
    local_inertia: InertiaTensor | None
    discrepancies: tuple[Text, ...]
    issues: tuple[Text, ...]


class DefinitionProperties(ContractModel):
    definition_id: Identifier
    geometry: KernelProperties
    properties: PropertyValues


class OccurrenceProperties(ContractModel):
    occurrence_id: Identifier
    definition_id: Identifier | None
    configuration_state: Literal["active", "suppressed", "unresolved"]
    properties: PropertyValues
    world_geometry_pose: RigidPose | None
    oriented_envelope: OrientedEnvelope | None
    world_envelope: Bounds | None
    world_centre_of_mass: CentreOfMass | None
    world_inertia: InertiaTensor | None
    issues: tuple[Text, ...]


class AssemblyProperties(ContractModel):
    assembly_id: Identifier
    root_occurrence_id: Identifier | None
    population: tuple[Identifier, ...]
    contributors: tuple[Identifier, ...]
    excluded_suppressed: tuple[Identifier, ...]
    excluded_containers: tuple[Identifier, ...]
    covered_by_inclusive_parent: tuple[Identifier, ...]
    unresolved_ownership: tuple[Identifier, ...]
    unresolved_configuration: tuple[Identifier, ...]
    missing_mass: tuple[Identifier, ...]
    known_mass_subtotal_kg: Annotated[FiniteNumber, Field(ge=0)]
    mass: Quantity | None
    known_volume_subtotal_mm3: Annotated[FiniteNumber, Field(ge=0)]
    volume_mm3: Annotated[FiniteNumber, Field(ge=0)] | None
    world_envelope: Bounds | None
    envelope_complete: bool
    centre_of_mass: CentreOfMass | None
    inertia: InertiaTensor | None
    weight_calculation: units.ArithmeticResult | None
    complete_for_requested_population: bool
    issues: tuple[Text, ...]


class SourceUnits(ContractModel):
    source: SourceBinding
    evidence: tuple[intake.UnitEvidence, ...]
    unit_state: Text


class PropertyCoverage(ContractModel):
    selected_occurrences: NonnegativeInteger
    measured_geometry_definitions: NonnegativeInteger
    unresolved_geometry_definitions: NonnegativeInteger
    input_imports: NonnegativeInteger
    definition_registries_checked: NonnegativeInteger
    occurrences_with_mass: NonnegativeInteger
    occurrences_with_world_mass_distribution: NonnegativeInteger
    metadata: metadata.MetadataCoverage
    unassociated_physical_fact_ids: tuple[Identifier, ...]
    complete_physical_acceptance: Literal[False] = False


LIMITATIONS = (
    "Source units and typed property evidence are retained; universal-interpreter geometry is already normalized to mm and is not rescaled.",
    "Part-local boxes, positioned oriented local-box envelopes and their world union are distinct; rotated box envelopes are conservative, not exact/minimum-volume shape bounds.",
    "Source mass is preferred only within its bound subject scope; conflicting or unusable declarations stay unresolved and density-derived alternatives remain visible.",
    "Material labels do not supply density. Volume times declared bulk density does not justify a uniform spatial distribution.",
    "COM/inertia require valid nonoverlapping closed-solid volume, selected mass and an explicit uniform-over-volume assumption; unsupported intra-part multi-material distributions remain unknown.",
    "Assembly distributions combine component masses and justified tensors through their exact poses, never a uniform-assembly-density assumption.",
    "Default terminal-occurrence aggregation preserves parent-material uncertainty. Explicit containers/inclusive subassemblies define ownership; parent and descendant contributors are never counted together.",
    "Known subtotals are not complete totals. Source hierarchy, material property calculations and synthetic native fixtures do not establish physical acceptance, handling suitability or safety applicability.",
    "Weight requires explicit gravity magnitude and has no inferred direction; no default gravity, torque, load capacity or safety rule is supplied.",
)


class PropertyData(ContractModel):
    definitions: tuple[DefinitionProperties, ...]
    occurrences: tuple[OccurrenceProperties, ...]
    assemblies: tuple[AssemblyProperties, ...]
    source_units: tuple[SourceUnits, ...]
    coverage: PropertyCoverage
    limitations: tuple[Text, ...] = LIMITATIONS


def _descendants(oid, occurrences):
    result, pending = set(), list(occurrences[oid].child_occurrence_ids)
    while pending:
        child = pending.pop()
        if child not in result:
            result.add(child); pending.extend(occurrences[child].child_occurrence_ids)
    return result


def _id(prefix, *values):
    return prefix+sha256(canonical_json_bytes(values)).hexdigest()


def _observation(request, reference, subject, role, value, kind, unit, evidence_status="inferred", sources=None, basis=None):
    return units.MeasurementObservation(record_id=_id("cad-physical-measure-",reference.model_dump(mode="json"),subject,role),
        revision=request.revision,value=value,unit=unit,quantity_kind=kind,
        attribution=units.MeasurementAttribution(subject_id=subject,role=role,purpose="physical_value",
            basis=basis or "Current physical property owner calculation",sources=sources or (reference,),evidence_status=evidence_status))


def _convert(observation, target):
    return units.convert_measurement(units.ConversionRequest(record_id=observation.record_id+":conversion",revision=observation.revision,
        observation=observation,target=units.QuantityTarget(quantity_kind=observation.quantity_kind,unit=target)))


def _arithmetic(request, reference, subject, role, left, right, target_kind, target_unit):
    return units.calculate_measurement(units.ArithmeticRequest(record_id=_id("cad-physical-calculation-",reference.model_dump(mode="json"),subject,role),
        revision=request.revision,left=left,right=right,operation="multiply",target=units.QuantityTarget(quantity_kind=target_kind,unit=target_unit),
        result_subject_id=subject,result_role=role,result_purpose="physical_value",result_basis="Declared inputs and current physical geometry; not engineering approval"))


def _near(a,b,settings):
    return isclose(a,b,rel_tol=settings.relative_roundoff,abs_tol=0.)


def _physical_evidence(observation, fact_id=None, discrepancies=()):
    conversion = _convert(observation,"kg" if observation.quantity_kind == "mass" else "kg/m**3")
    issues = [i.message for i in conversion.issues]
    if observation.attribution.evidence_status not in {"declared","verified"} or observation.unresolved_reason:
        issues.append("Source property is not a resolved declared/verified measurement; original evidence status retained")
    if discrepancies:
        issues.append("Explicit metadata discrepancies remain unreconciled; no source winner selected")
    value = conversion.quantity.normalized.value if conversion.quantity else None
    if value is not None and (value < 0 or (observation.quantity_kind == "density" and value == 0)):
        issues.append("Physical mass must be nonnegative and density positive")
    return PhysicalEvidence(observation=observation,conversion=conversion,metadata_fact_id=fact_id,
        metadata_discrepancies=tuple(discrepancies),usable=not issues,issues=tuple(issues))


def _metadata_evidence(request, fact):
    value = fact.original.value
    kind = fact.category
    typed = isinstance(value,Quantity)
    semantic = fact.representation in {"metadata","semantic_pmi","material_assignments"}
    observation = units.MeasurementObservation(record_id=_id("cad-physical-source-",request.metadata.as_reference().model_dump(mode="json"),fact.fact_id),
        revision=request.revision,value=value.value if typed else None,unit=value.unit if typed else None,quantity_kind=kind,
        representation="scalar" if typed else "unsupported",supplied_expression=None if typed else str(value),source_field=fact.original.property_id,
        unresolved_reason=None if semantic and typed and value.quantity_kind==kind else "Missing typed physical quantity, incompatible meaning or non-semantic annotation",
        attribution=units.MeasurementAttribution(subject_id=structure.canonical_id(fact.original.subject),role=kind,purpose="physical_value",
            basis="Exact source physical-property declaration; no engineering validation",sources=(request.metadata.as_reference(),),evidence_status="declared" if semantic else "unresolved"))
    discrepancies=tuple(d for d in request.metadata.request.discrepancies if fact.original in d.cad_properties)
    return _physical_evidence(observation,fact.fact_id,discrepancies)


def _chosen(evidence, kind, settings):
    items = [e for e in evidence if e.observation.quantity_kind==kind]
    if not items: return None,None
    if any(not e.usable for e in items): return None,"Unusable source "+kind+" declarations retained"
    values = [e.conversion.quantity.normalized for e in items]
    if not all(_near(values[0].value,v.value,settings) for v in values[1:]): return None,"Conflicting source "+kind+" declarations retained"
    return values[0],None


def _inertia_scale():
    from backend.app.core.measurements import normalize_measurement
    return normalize_measurement({'value':1.,'unit':'kg*mm**2'},target_unit='kg*m**2')['value']


def _weight(request, reference, subject, mass, basis):
    if mass is None or request.gravity is None: return None
    gravity=_convert(request.gravity,"m/s**2")
    if (gravity.quantity is None or gravity.quantity.normalized.value<0 or request.gravity.unresolved_reason
            or request.gravity.attribution.evidence_status in {"rejected","unresolved","conflicting"}):
        return None
    observation = _observation(request,reference,subject,"mass_for_weight",mass.value,"mass",mass.unit,
        "declared" if basis=="source_declared" else "inferred")
    result = _arithmetic(request,reference,subject,"weight_magnitude",observation,request.gravity,"force","N")
    # Negative gravity magnitudes are not silently interpreted as vector directions.
    if result.quantity and result.quantity.value < 0: return None
    return result


def _values(request, reference, subject, kernel, evidence, materials, distributions, scale):
    sourced, mass_issue = _chosen(evidence,"mass",request.settings)
    density, density_issue = _chosen(evidence,"density",request.settings)
    issues = [i for i in (mass_issue,density_issue) if i]
    calculated = None
    if kernel and kernel.volume_mm3 is not None and density is not None:
        volume = _observation(request,reference,subject,"solid_volume",kernel.volume_mm3,"volume","mm3")
        density_observation = _observation(request,reference,subject,"declared_bulk_density",density.value,"density",density.unit,"declared")
        calculated = _arithmetic(request,reference,subject,"volume_density_mass",volume,density_observation,"mass","kg")
    declared_mass_present = any(e.observation.quantity_kind=="mass" for e in evidence)
    mass = sourced if declared_mass_present else calculated.quantity if calculated else None
    basis = "source_declared" if sourced else "volume_times_declared_density" if mass else "unresolved"
    discrepancies = list(dict.fromkeys("Unreconciled metadata discrepancy "+d.discrepancy_id+": "+d.detail
        for e in evidence for d in e.metadata_discrepancies))
    if sourced and calculated and calculated.quantity and not _near(sourced.value,calculated.quantity.value,request.settings):
        discrepancies.append("Sourced mass differs from volume times declared density; source selected within this subject, both values retained")
    centre, inertia = None,None
    if len(distributions) != 1:
        issues.append("Spatial mass distribution is unknown or has competing explicit assumptions")
    elif not kernel or kernel.volume_mm3 is None or mass is None or mass.value<=0:
        issues.append("Spatial mass properties require positive selected mass and valid closed-solid volume")
    else:
        centre = CentreOfMass(frame_id=kernel.local_bounds.frame_id,coordinates_mm=kernel.centroid_mm)
        tensor = tuple(v * mass.value/kernel.volume_mm3 * scale for v in kernel.central_geometric_inertia_mm5)
        inertia = InertiaTensor(frame_id=centre.frame_id,about_centre_mm=centre.coordinates_mm,matrix=tensor)
    weight = _weight(request,reference,subject,mass,basis)
    if request.gravity is None: issues.append("Weight force unavailable without explicit gravity magnitude")
    elif weight is None or weight.quantity is None: issues.append("Weight force unresolved from mass/gravity evidence")
    if mass is None: issues.append("Mass unresolved; no default density or nominal material lookup")
    return PropertyValues(evidence=tuple(evidence),material_fact_ids=tuple(materials),density=density,sourced_mass=sourced,
        volume_density_calculation=calculated,mass=mass,mass_basis=basis,weight_calculation=weight,distribution=tuple(distributions),
        local_centre_of_mass=centre,local_inertia=inertia,discrepancies=tuple(discrepancies),issues=tuple(issues))


def _bounds(frame, points, basis):
    low = tuple(min(p[i] for p in points) for i in range(3)); high = tuple(max(p[i] for p in points) for i in range(3))
    return Bounds(frame_id=frame,minimum_mm=low,maximum_mm=high,size_mm=tuple(b-a for a,b in zip(low,high)),basis=basis)


def _rotate_tensor(matrix, pose):
    r = pose.matrix
    return tuple(fsum(r[4*i+a]*matrix[3*a+b]*r[4*j+b] for a in range(3) for b in range(3)) for i in range(3) for j in range(3))


def _world(occurrence, mapping, kernel, properties):
    pose, oriented, envelope, centre, inertia = None,None,None,None,None
    if mapping and occurrence.world_transform:
        local = mapping.occurrence_from_geometry
        pose = RigidPose(parent_frame_id=occurrence.world_transform.parent_frame_id,child_frame_id=local.child_frame_id,
            matrix=structure._product(occurrence.world_transform.matrix,local.matrix))
        if kernel and kernel.local_bounds:
            box = kernel.local_bounds
            corners = tuple(features._point(pose.matrix,p) for p in product(*zip(box.minimum_mm,box.maximum_mm)))
            oriented = OrientedEnvelope(local_box=box,world_geometry_pose=pose,world_corners_mm=corners)
            envelope = _bounds(pose.parent_frame_id,corners,"transformed_local_box_conservative")
        if properties.local_centre_of_mass:
            centre = CentreOfMass(frame_id=pose.parent_frame_id,coordinates_mm=features._point(pose.matrix,properties.local_centre_of_mass.coordinates_mm))
            inertia = InertiaTensor(frame_id=pose.parent_frame_id,about_centre_mm=centre.coordinates_mm,matrix=_rotate_tensor(properties.local_inertia.matrix,pose))
    return pose,oriented,envelope,centre,inertia


def _aggregate(request, reference, assembly_id, root, population, originals, rows, kernels, ownership, scale):
    contributors, suppressed, containers, covered, uncertain, configurations = [],[],[],[],[],[]
    population = set(population)
    for oid in sorted(population):
        original = originals[oid]
        ancestor = original.parent_occurrence_id
        has_inclusive_ancestor = False
        while ancestor in originals:
            if ancestor in population and ancestor in ownership and ownership[ancestor].role=="inclusive_subassembly": has_inclusive_ancestor=True;break
            ancestor = originals[ancestor].parent_occurrence_id
        if has_inclusive_ancestor: covered.append(oid);continue
        state = original.effective_configuration_state
        if state=="suppressed": suppressed.append(oid);continue
        if state=="unresolved": configurations.append(oid);continue
        role = ownership.get(oid)
        if role and role.role=="hierarchy_container_only": containers.append(oid);continue
        if role and role.role=="inclusive_subassembly": contributors.append(oid);continue
        if original.child_occurrence_ids:
            uncertain.append(oid)
        else:
            contributors.append(oid)
        if original.parent_status=="unresolved" and oid not in uncertain: uncertain.append(oid)
    missing = tuple(i for i in contributors if rows[i].properties.mass is None)
    known_mass = fsum(rows[i].properties.mass.value for i in contributors if rows[i].properties.mass is not None)
    valid_scope = bool(contributors) and not uncertain and not configurations
    complete = valid_scope and not missing
    mass = Quantity(value=known_mass,unit="kg",quantity_kind="mass") if complete else None
    vols = [kernels.get(originals[i].definition_id) for i in contributors]
    known_volume = fsum(k.volume_mm3 for k in vols if k and k.volume_mm3 is not None)
    volume = known_volume if valid_scope and all(k and k.volume_mm3 is not None for k in vols) else None
    boxes = [rows[i].world_envelope for i in contributors if rows[i].world_envelope]
    frame = request.features.request.catalog.request.structure.request.world_frame_id
    envelope = _bounds(frame,[p for b in boxes for p in (b.minimum_mm,b.maximum_mm)],"union_of_positioned_local_boxes") if boxes else None
    envelope_complete = valid_scope and len(boxes)==len(contributors)
    centre, inertia = None,None
    if complete and known_mass>0 and all(rows[i].world_centre_of_mass and rows[i].world_inertia for i in contributors):
        coordinates = tuple(fsum(rows[i].properties.mass.value*rows[i].world_centre_of_mass.coordinates_mm[j] for i in contributors)/known_mass for j in range(3))
        centre = CentreOfMass(frame_id=frame,coordinates_mm=coordinates)
        components = []
        for oid in contributors:
            row = rows[oid]
            delta = tuple(v-c for v,c in zip(row.world_centre_of_mass.coordinates_mm,coordinates))
            squared = fsum(d*d for d in delta)
            components.append(tuple(row.world_inertia.matrix[3*i+j]+row.properties.mass.value*((squared if i==j else 0)-delta[i]*delta[j])*scale for i in range(3) for j in range(3)))
        inertia = InertiaTensor(frame_id=frame,about_centre_mm=coordinates,matrix=tuple(fsum(c[i] for c in components) for i in range(9)))
    issues = []
    if uncertain: issues.append("Parent material ownership or source hierarchy unresolved; terminal-occurrence subtotal is not a complete assembly total")
    if configurations: issues.append("Unresolved occurrence configuration prevents complete totals")
    if missing: issues.append("Required contributors have unresolved mass")
    if not contributors: issues.append("No physical contributors established; zero is not a measured empty-assembly total")
    if centre is None: issues.append("Complete assembly mass distribution unavailable; no uniform assembly density assumed")
    if not envelope_complete: issues.append("Available world envelope covers only supported positioned contributors")
    if root and not _descendants(root,originals) <= population: issues.append("Requested population omits descendants of this hierarchy root")
    return AssemblyProperties(assembly_id=assembly_id,root_occurrence_id=root,population=tuple(sorted(population)),contributors=tuple(contributors),
        excluded_suppressed=tuple(suppressed),excluded_containers=tuple(containers),covered_by_inclusive_parent=tuple(covered),unresolved_ownership=tuple(uncertain),
        unresolved_configuration=tuple(configurations),missing_mass=missing,known_mass_subtotal_kg=known_mass,mass=mass,
        known_volume_subtotal_mm3=known_volume,volume_mm3=volume,world_envelope=envelope,envelope_complete=envelope_complete,
        centre_of_mass=centre,inertia=inertia,weight_calculation=_weight(request,reference,assembly_id,mass,"aggregate"),complete_for_requested_population=complete,issues=tuple(issues))


def _derive(request, kernel):
    fr = request.features
    reference = request.as_reference()
    originals = {o.occurrence.occurrence_id:o.occurrence for o in fr.request.catalog.catalog.occurrences}
    definitions = {d.definition.definition_id:d.definition for d in fr.request.catalog.catalog.definitions}
    expected = tuple(sorted(definitions))
    if tuple(k.definition_id for k in kernel.definitions)!=expected: raise ValueError("Physical kernel definition inventory differs from current catalogue")
    kernels = {k.definition_id:k for k in kernel.definitions}
    for k in kernel.definitions:
        if k.feature_geometry!=fr.as_reference(): raise ValueError("Physical kernel geometry reference is stale")
        if k.status=="measured" and any(v is None for v in (k.local_bounds,k.volume_mm3,k.centroid_mm,k.central_geometric_inertia_mm5)):
            raise ValueError("Measured physical integrals require all geometry values")
        if k.status!="measured" and any(v is not None for v in (k.volume_mm3,k.centroid_mm,k.central_geometric_inertia_mm5)):
            raise ValueError("Unresolved geometry cannot supply physical integrals")
        if k.checked_solid_pairs>k.total_solid_pairs or (k.status=="measured" and k.checked_solid_pairs!=k.total_solid_pairs):
            raise ValueError("Physical volume requires checked multi-solid overlap scope")
    evidence, materials, distributions = {},{},{}
    identity = {d.source.identity():("definition",did) for did,d in definitions.items()}
    identity.update({o.source.identity():("occurrence",oid) for oid,o in originals.items()})
    unused = []
    for fact in request.metadata.metadata.facts:
        key = identity.get(fact.original.subject.identity())
        if fact.category in {"mass","density"}:
            if key is None: unused.append(fact.fact_id)
            else: evidence.setdefault(key,[]).append(_metadata_evidence(request,fact))
        elif fact.category in {"material","grade"} and key: materials.setdefault(key,[]).append(fact.fact_id)
    for declaration in request.declarations:
        key = (declaration.subject.kind,declaration.subject.target_id)
        evidence.setdefault(key,[]).append(_physical_evidence(declaration.observation))
    for distribution in request.distributions:
        distributions.setdefault((distribution.subject.kind,distribution.subject.target_id),[]).append(distribution)
    scale = _inertia_scale()
    definition_rows = []
    for did in expected:
        key=("definition",did)
        definition_rows.append(DefinitionProperties(definition_id=did,geometry=kernels[did],
            properties=_values(request,reference,did,kernels[did],evidence.get(key,()),materials.get(key,()),distributions.get(key,()),scale)))
    selected = tuple(sorted(request.occurrence_ids if request.occurrence_ids is not None else originals))
    placements = {p.occurrence_id:p for p in fr.request.placements}
    rows = {}
    for oid in selected:
        original = originals[oid]; did=original.definition_id
        keys = (("definition",did),("occurrence",oid))
        values = _values(request,reference,oid,kernels.get(did),[e for k in keys for e in evidence.get(k,())],
            [m for k in keys for m in materials.get(k,())],[d for k in keys for d in distributions.get(k,())],scale)
        world = _world(original,placements.get(oid),kernels.get(did),values)
        issues = list(original.issues)
        if world[0] is None: issues.append("World geometry pose unknown without explicit mapping and source world pose")
        rows[oid] = OccurrenceProperties(occurrence_id=oid,definition_id=did,configuration_state=original.effective_configuration_state,properties=values,
            world_geometry_pose=world[0],oriented_envelope=world[1],world_envelope=world[2],world_centre_of_mass=world[3],world_inertia=world[4],issues=tuple(issues))
    ownership = {o.occurrence_id:o for o in request.hierarchy_ownership}
    assemblies = [_aggregate(request,reference,"requested-assembly",None,selected,originals,rows,kernels,ownership,scale)]
    for oid in selected:
        if originals[oid].child_occurrence_ids:
            population = ({oid}|_descendants(oid,originals)) & set(selected)
            assemblies.append(_aggregate(request,reference,"subassembly:"+oid,oid,population,originals,rows,kernels,ownership,scale))
    if len(definition_rows)+len(rows)+len(assemblies)+sum(len(r.properties.evidence) for r in rows.values())>request.settings.max_records:
        raise ValueError("Physical property record limit exceeded; no silent truncation")
    files = fr.request.catalog.request.structure.request.adapter.request.intake.files
    sources = {s.source_id:s for s in fr.request.catalog.request.structure.request.adapter.request.intake.request.context.sources}
    return PropertyData(definitions=tuple(definition_rows),occurrences=tuple(rows.values()),assemblies=tuple(assemblies),
        source_units=tuple(SourceUnits(source=sources[f.source_id],evidence=f.units,unit_state=f.unit_state) for f in files),
        coverage=PropertyCoverage(selected_occurrences=len(rows),measured_geometry_definitions=sum(k.status=="measured" for k in kernel.definitions),
            unresolved_geometry_definitions=sum(k.status!="measured" for k in kernel.definitions),input_imports=kernel.input_imports,
            definition_registries_checked=kernel.definition_registries_checked,occurrences_with_mass=sum(r.properties.mass is not None for r in rows.values()),
            occurrences_with_world_mass_distribution=sum(r.world_centre_of_mass is not None for r in rows.values()),metadata=request.metadata.metadata.coverage,
            unassociated_physical_fact_ids=tuple(unused)))


def _read_shapes(content):
    """Reuse the universal interpreter's exact STEP traversal/identity convention."""
    import cadquery as cq
    digest=sha256(content).hexdigest()
    with TemporaryDirectory(prefix="wi-properties-") as temporary:
        path=Path(temporary)/"geometry.step";path.write_bytes(content)
        try: assembly=cq.Assembly.load(str(path),importType="STEP",unit="MM")
        except Exception as exc:
            if str(exc)!="Step file does not contain an assembly": raise
            assembly=cq.Assembly(name="geometry")
            for i,shape in enumerate(cq.importers.importStep(str(path),unit="MM").vals(),1): assembly.add(shape,name=f"geometry_{i}")
        known=[]
        def visit(node):
            for shape in node.shapes:
                if shape.Faces() or shape.Edges() or shape.Vertices():
                    if not any(shape.isSame(old) for old in known): known.append(shape)
            for child in node.children: visit(child)
        visit(assembly)
    return {f"{digest}:part:{i}":s for i,s in enumerate(known,1)}


def _execute(request, package):
    source=package.catalog.structure.source
    geometry={d.definition_id:d for d in request.features.features.definitions}
    reports={r.record_id:r for r in request.features.request.catalog.request.interpreter_reports}
    cache={};results=[];attempted=checks=pairs_checked=0
    for did in sorted(d.definition.definition_id for d in request.features.request.catalog.catalog.definitions):
        d=geometry.get(did)
        base=dict(definition_id=did,feature_geometry=request.features.as_reference(),local_bounds=None,volume_mm3=None,centroid_mm=None,
            central_geometric_inertia_mm5=None,solid_count=0,checked_solid_pairs=0,total_solid_pairs=0)
        if not d or d.geometry_json is None:
            results.append(KernelProperties(**base,status="unavailable",issues=("No current executed definition geometry",)));continue
        if attempted>=request.settings.max_definitions_evaluated:
            results.append(KernelProperties(**base,status="budget_exhausted",issues=("Physical definition execution budget exhausted",)));continue
        attempted+=1
        try:
            from OCP.BRepGProp import BRepGProp
            from OCP.GProp import GProp_GProps
            report=reports[d.report.record_id]
            if report.record_id not in cache:
                content=source.artifacts[report.input_artifact.artifact_id] if report.input_artifact else source.originals[report.source.source_id]
                try: cache[report.record_id]=_read_shapes(content)
                except Exception as exc: cache[report.record_id]=exc
            if isinstance(cache[report.record_id],Exception): raise cache[report.record_id]
            shape=cache[report.record_id][d.interpreter_part_id]
            actual=interpreter.interpret_geometry(shape,d.interpreter_part_id)
            if canonical_json_bytes(actual)!=canonical_json_bytes(features._json(d.geometry_json)): raise ValueError("Physical shape registry differs from current executed geometry")
            checks+=1
            bounds=actual['bounds_local_mm']
            base['local_bounds']=Bounds(frame_id=d.local_frame_id,minimum_mm=tuple(bounds['min']),maximum_mm=tuple(bounds['max']),size_mm=tuple(bounds['size']),basis="kernel_local_axis_aligned")
            solids=shape.Solids();base['solid_count']=len(solids);base['total_solid_pairs']=len(solids)*(len(solids)-1)//2
            if actual['net_volume_mm3'] is None:
                results.append(KernelProperties(**base,status="geometry_only",issues=("Invalid, open, mixed or unresolved solid volume; bounds are geometric descriptions only",)));continue
            issue=None
            for a,b in combinations(solids,2):
                if pairs_checked>=request.settings.max_solid_pairs_checked:
                    issue="Multi-solid intersection budget exhausted; volume/distribution not established";break
                pairs_checked+=1;base['checked_solid_pairs']+=1
                if a.intersect(b).Volume()>request.settings.volume_roundoff_mm3:
                    issue="Overlapping solids inside a definition; summed volume would double-count material";break
            if issue:
                results.append(KernelProperties(**base,status="geometry_only",issues=(issue,)));continue
            integral=GProp_GProps();BRepGProp.VolumeProperties_s(shape.wrapped,integral)
            volume=integral.Mass();centre=integral.CentreOfMass();tensor=integral.MatrixOfInertia()
            if not isclose(volume,actual['net_volume_mm3'],rel_tol=request.settings.relative_roundoff,abs_tol=request.settings.volume_roundoff_mm3):
                raise ValueError("Kernel physical integral differs from checked solid volume")
            base.update(volume_mm3=volume,centroid_mm=(centre.X(),centre.Y(),centre.Z()),
                central_geometric_inertia_mm5=tuple(tensor.Value(i,j) for i in range(1,4) for j in range(1,4)))
            results.append(KernelProperties(**base,status="measured",issues=()))
        except Exception as exc:
            base.update(volume_mm3=None,centroid_mm=None,central_geometric_inertia_mm5=None)
            results.append(KernelProperties(**base,status="failed",issues=("Physical geometry execution failed: "+type(exc).__name__+": "+str(exc),)))
    return KernelReport(definitions=tuple(results),input_imports=len(cache),definition_registries_checked=checks)


class PropertyResult(PropertyRecord):
    implementation_revision: Literal["wi-cad-physical-properties-1"] = IMPLEMENTATION_REVISION
    request: PropertyRequest
    kernel: KernelReport
    properties: PropertyData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id!=self.request.record_id+":properties" or self.revision!=self.request.revision: raise ValueError("Physical result identity differs from request")
        if canonical_json_bytes(self.properties.model_dump(mode="json"))!=canonical_json_bytes(_derive(self.request,self.kernel).model_dump(mode="json")):
            raise ValueError("Physical snapshot differs from declarations, geometry, assumptions, aggregation or coverage")
        return self

    def assert_current(self, request):
        if self.request.as_reference()!=PropertyRequest.model_validate(request).as_reference(): raise ValueError("Stale physical source/settings/assumptions/frames/engine")


@dataclass(frozen=True)
class PropertyPackage:
    result: PropertyResult
    features: features.FeaturePackage
    metadata: metadata.MetadataPackage

    def assert_current(self, request):
        reload_physical_properties(self.result.model_dump_json(),request,self.features,self.metadata)


def build_physical_properties(request: PropertyRequest, feature_package: features.FeaturePackage, metadata_package: metadata.MetadataPackage) -> PropertyPackage:
    request=PropertyRequest.model_validate(request)
    if engine_stamp()!=request.engine: raise ValueError("Physical runtime/measurement/owner code differs from requested engine")
    current=features.reload_part_features(feature_package.result.model_dump_json(),request.features.request,feature_package.catalog)
    if current.result.as_reference()!=request.features.as_reference(): raise ValueError("Physical feature package differs from requested result")
    properties=metadata.reload_cad_metadata(metadata_package.result.model_dump_json(),request.metadata.request,current.catalog.structure.source)
    if properties.result.as_reference()!=request.metadata.as_reference(): raise ValueError("Physical metadata package differs from requested result")
    kernel=_execute(request,current)
    return PropertyPackage(PropertyResult(record_id=request.record_id+":properties",revision=request.revision,request=request,kernel=kernel,properties=_derive(request,kernel)),current,properties)


def reload_physical_properties(serialized: str | bytes, current_request: PropertyRequest, feature_package: features.FeaturePackage, metadata_package: metadata.MetadataPackage) -> PropertyPackage:
    result=PropertyResult.model_validate_json(serialized);result.assert_current(current_request)
    rebuilt=build_physical_properties(current_request,feature_package,metadata_package)
    if result.as_reference()!=rebuilt.result.as_reference(): raise ValueError("Physical snapshot differs from actual current byte/kernel execution")
    return rebuilt


@dataclass(frozen=True)
class PhysicalHandoff:
    """Existing consumer contracts; register inputs in the consumers' evidence contexts."""
    load: object
    workplace_input: object
    safety_input: object


def physical_handoff(package: PropertyPackage, current_request: PropertyRequest, *, occurrence_id: str | None = None,
                     assembly_id: str | None = None) -> PhysicalHandoff:
    """Project checked values without creating safety facts, device choices or capacities.

    Safety rule/fact ID, task scope, provider and validity belong to the caller and
    safety owner. Aggregate values are not assigned to every member occurrence.
    """
    import handling_fixture_context as handling
    import workplace_context as workplace
    import osha_safety_bridge as safety
    if (occurrence_id is None)==(assembly_id is None): raise ValueError("Select exactly one occurrence or assembly property scope")
    current=reload_physical_properties(package.result.model_dump_json(),current_request,package.features,package.metadata)
    data=current.result.properties;reference=current.result.as_reference()
    if occurrence_id is not None:
        row=next((r for r in data.occurrences if r.occurrence_id==occurrence_id),None)
        if row is None: raise ValueError("Unknown physical handoff occurrence")
        mass=row.properties.mass;weight=row.properties.weight_calculation;centre=row.world_centre_of_mass
        dimensions=row.world_envelope
        if dimensions is None:
            definition=next((d for d in data.definitions if d.definition_id==row.definition_id),None)
            dimensions=definition.geometry.local_bounds if definition else None
        ids=(occurrence_id,);basis=row.properties.mass_basis
        gaps=(*row.properties.issues,*row.properties.discrepancies,*row.issues)
        if row.configuration_state!="active":
            mass=None;weight=None;centre=None;gaps=(*gaps,"Non-active/unresolved occurrence configuration; no active handling mass supplied")
        original=next((e.observation for e in row.properties.evidence if e.usable and e.observation.quantity_kind=="mass"),None) if basis=="source_declared" else None
    else:
        row=next((a for a in data.assemblies if a.assembly_id==assembly_id),None)
        if row is None: raise ValueError("Unknown physical handoff assembly")
        mass=row.mass;weight=row.weight_calculation;centre=row.centre_of_mass;dimensions=row.world_envelope
        ids=row.contributors if row.complete_for_requested_population else row.population
        basis="aggregate";original=None;gaps=row.issues
        if not row.envelope_complete: dimensions=None
    if not ids: raise ValueError("Empty physical scope cannot create a handling load")
    load_id=_id("cad-physical-load-",reference.model_dump(mode="json"),occurrence_id,assembly_id)
    def fact(role,value,kind,unit,evidence_status="inferred",basis_detail=None):
        observation=units.MeasurementObservation(record_id=load_id+":"+role,revision=current.result.revision,value=value,unit=unit,quantity_kind=kind,
            attribution=units.MeasurementAttribution(subject_id=load_id,role=role,purpose="physical_value",sources=(reference,),
                basis=basis_detail or "Current attributed physical properties, original evidence retained by owner",evidence_status=evidence_status))
        return handling.MeasuredFact(observation=observation,target=units.QuantityTarget(quantity_kind=kind,unit={"mass":"kg","force":"N","length":"mm"}[kind]))
    mass_fact=fact("mass",original.value if original else mass.value,"mass",original.unit if original else mass.unit,
        "declared" if basis=="source_declared" else "inferred") if mass else None
    weight_fact=fact("weight_magnitude",weight.quantity.value,"force",weight.quantity.unit) if weight and weight.quantity else None
    com=handling.CentreOfMass(frame_id=centre.frame_id,coordinates=tuple(fact("centre_of_mass_"+axis,v,"length","mm") for axis,v in zip("xyz",centre.coordinates_mm))) if centre else None
    dims=tuple(fact("envelope_size_"+axis,v,"length","mm",basis_detail=dimensions.basis+" in frame "+dimensions.frame_id)
        for axis,v in zip("xyz",dimensions.size_mm)) if dimensions else ()
    load=handling.LoadProperties(record_id=load_id,revision=current.result.revision,occurrence_ids=ids,sources=(reference,),mass=mass_fact,
        weight_force=weight_fact,centre_of_mass=com,dimensions=dims,geometry=(reference,),gaps=tuple(dict.fromkeys(gaps)))
    sources={}
    request=current.result.request
    for context in (request.features.request.catalog.request.structure.request.adapter.request.intake.request.context,
                    request.features.request.catalog.request.current_context,request.metadata.request.current_context,request.context):
        if context:
            sources.update({s.source_id:s for s in context.sources})
    bindings=tuple(sources[k] for k in sorted(sources))
    # Workplace inputs register artifact provenance. Their entity vocabulary has
    # no CAD occurrence; do not invent a product identity or mapping here.
    return PhysicalHandoff(load=load,workplace_input=workplace.WorkplaceInput(record=reference,kind="cad",sources=bindings,entities=()),
        safety_input=safety.SafetyInput(record=reference,sources=bindings,entities=tuple(safety.EntityKey(kind="occurrence",target_id=i) for i in ids)))
