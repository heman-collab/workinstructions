"""CAD intake and geometry validation (frozen mindmap cad_intake_validation).

Read-only byte intake. Native interpretation belongs to Native CAD format
adapters; this module neither translates nor repairs an uploaded model.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
import re
import struct
from types import MappingProxyType
from typing import Annotated, Callable, Literal, Mapping, Self

from pydantic import AfterValidator, Field, StrictBool, model_validator

from run_records import RunDiagnostic
from work_instruction.assembly_contracts import (
    ContractContext, Quantity, RecordReference, ScopeTarget, SourceBinding,
    SourceRecord, VersionedRecord, normalize_quantity,
)
from work_instruction.contract_core import (
    ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Text, unique,
)

BUBBLE_NAME = "CAD intake and geometry validation"
OWNER_ID = "cad_intake_validation"
SCHEMA = "cad-intake-validation/1"
IMPLEMENTATION_REVISION = "wi-cad-intake-validation-2"
CheckName = Literal["open_shells", "topology"]
CapabilityName = Literal["units", "dependencies", "open_shells", "topology"]


def _package_path(value: str) -> str:
    if (value.startswith("/") or "\\" in value or ":" in value
            or any(p in {"", ".", ".."} or p.endswith((" ", ".")) for p in value.split("/"))):
        raise ValueError("Package paths must be unambiguous relative paths using /")
    return value


PackagePath = Annotated[Identifier, AfterValidator(_package_path)]


class IntakeRecord(VersionedRecord):
    schema_version: Literal["cad-intake-validation/1"] = SCHEMA


class PackageFile(ContractModel):
    path: PackagePath
    source: SourceRecord

    @model_validator(mode="after")
    def cad_only(self) -> Self:
        if self.source.kind != "cad":
            raise ValueError("CAD intake requires CAD source records")
        return self


class DeclaredOrigin(ContractModel):
    cad_system: Text
    version: Text | None = None


class ReaderCapability(ContractModel):
    """Supplied verified capability, not a registry or authenticity certificate."""
    reader: RecordReference
    formats: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    versions: Annotated[tuple[Text, ...], Field(min_length=1)]
    checks: tuple[CapabilityName, ...] = ()
    geometry_basis: Literal["original", "translated"]
    verification_basis: Text

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique(self.formats, "reader formats")
        unique(self.versions, "reader versions")
        unique(self.checks, "reader checks")
        return self


class ReaderAssignment(ContractModel):
    source_id: Identifier
    capability: ReaderCapability


class RequiredReference(ContractModel):
    owner_source_id: Identifier
    reference: Text
    target_source_id: Identifier | None = None


class IntakeLimits(ContractModel):
    max_bytes: PositiveInteger = 134217728
    max_mesh_facets: PositiveInteger = 200000


class IntakeRequest(IntakeRecord):
    context: ContractContext
    files: Annotated[tuple[PackageFile, ...], Field(min_length=1)]
    root_source_id: Identifier
    declared_origin: DeclaredOrigin | None = None
    selected_configuration: Text | None = None
    required_references: tuple[RequiredReference, ...] = ()
    readers: tuple[ReaderAssignment, ...] = ()
    limits: IntakeLimits = Field(default_factory=IntakeLimits)

    @model_validator(mode="after")
    def coherent(self) -> Self:
        ids = unique((f.source.source_id for f in self.files), "package source IDs")
        unique((f.path.casefold() for f in self.files), "case-insensitive package paths")
        unique((r.source_id for r in self.readers), "reader assignments")
        unique(((r.owner_source_id, r.reference) for r in self.required_references), "required references")
        if self.root_source_id not in ids:
            raise ValueError("Root source must belong to the package inventory")
        bindings = {s.source_id: s for s in self.context.sources}
        for f in self.files:
            s = f.source
            if s.availability == "available":
                if bindings.get(s.source_id) != _binding(s):
                    raise ValueError("Available CAD source must match the current context revision/hash")
        if any(r.source_id not in ids for r in self.readers):
            raise ValueError("Reader assignment has no package source")
        if any(r.owner_source_id not in ids for r in self.required_references):
            raise ValueError("Reference owner has no package source")
        refs = {}
        for r in self.readers:
            cap = r.capability
            if cap.reader.record_id in refs and refs[cap.reader.record_id] != cap:
                raise ValueError("Conflicting reader identity/capability")
            refs[cap.reader.record_id] = cap
        return self


def _binding(source: SourceRecord) -> SourceBinding:
    return SourceBinding(source_id=source.source_id, revision=source.revision,
                         content_sha256=source.content_sha256)


class FormatFinding(ContractModel):
    format: Identifier | None
    version: Text | None = None
    basis: Literal["content_signature", "content_structure", "verified_reader", "unidentified"]
    detail: Text


class UnitEvidence(ContractModel):
    unit: Text
    scope: Text
    basis: Literal["declared", "file"]
    detail: Text


class GeometryCheck(ContractModel):
    check: CheckName
    status: Literal["passed", "failed", "not_checked"]
    method: Text
    scope: Text
    checked_entities: NonnegativeInteger
    issue_count: NonnegativeInteger
    detail: Text

    @model_validator(mode="after")
    def truthful(self) -> Self:
        if self.status == "not_checked":
            if self.checked_entities or self.issue_count:
                raise ValueError("Unchecked work cannot claim checked entities or findings")
        elif self.checked_entities == 0:
            raise ValueError("Checked geometry must identify a nonempty checked population")
        if (self.status == "failed") != (self.issue_count > 0):
            raise ValueError("Failed geometry requires findings; passed geometry cannot contain them")
        return self


class InspectionScope(ContractModel):
    request: RecordReference
    source: SourceBinding
    reader: RecordReference


class InspectionReport(IntakeRecord):
    scope: InspectionScope
    format: Identifier
    version: Text
    units: tuple[UnitEvidence, ...] = ()
    references: tuple[RequiredReference, ...] = ()
    dependency_inventory: Literal["complete_for_file", "partial", "not_checked"] = "not_checked"
    geometry: tuple[GeometryCheck, ...] = ()
    limitations: Annotated[tuple[Text, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((c.check for c in self.geometry), "geometry checks")
        unique(((r.owner_source_id, r.reference) for r in self.references), "reader references")
        if self.units and any(u.basis != "file" for u in self.units):
            raise ValueError("Reader unit evidence must describe file evidence")
        if self.references and self.dependency_inventory == "not_checked":
            raise ValueError("Reported references require an inspected dependency inventory")
        return self


@dataclass(frozen=True)
class InspectionInput:
    request: IntakeRequest
    scope: InspectionScope
    capability: ReaderCapability
    originals: Mapping[str, bytes]


Inspector = Callable[[InspectionInput], InspectionReport]


class FileManifest(ContractModel):
    file: PackageFile
    byte_count: NonnegativeInteger | None
    preserved: StrictBool

    @model_validator(mode="after")
    def preservation(self) -> Self:
        if self.preserved != (self.file.source.availability == "available"):
            raise ValueError("Preservation must match available original bytes")
        if self.preserved != (self.byte_count is not None):
            raise ValueError("Preserved originals require a byte count")
        return self


class DependencyFinding(ContractModel):
    reference: RequiredReference
    status: Literal["present", "missing", "unresolved"]
    target: SourceBinding | None


class RepairProposal(ContractModel):
    source: SourceBinding
    check: CheckName
    suggestion: Text
    disposition: Literal["proposed_only"] = "proposed_only"


class FileAssessment(ContractModel):
    source_id: Identifier
    detection: FormatFinding
    units: tuple[UnitEvidence, ...]
    unit_state: Literal["known", "missing", "unrecognized", "conflicted"]
    dependency_inventory: Literal["complete_for_file", "partial", "not_checked"]
    geometry: tuple[GeometryCheck, ...]
    inspection: InspectionReport | None = None
    issues: tuple[Text, ...]
    limitations: Annotated[tuple[Text, ...], Field(min_length=1)]


class IntakeResult(IntakeRecord):
    implementation_revision: Literal["wi-cad-intake-validation-2"] = IMPLEMENTATION_REVISION
    request: IntakeRequest
    manifest: tuple[FileManifest, ...]
    files: tuple[FileAssessment, ...]
    dependencies: tuple[DependencyFinding, ...]
    repair_proposals: tuple[RepairProposal, ...]
    assembly_coverage: Literal["not_established", "incomplete"]
    diagnostics: tuple[RunDiagnostic, ...]

    @model_validator(mode="after")
    def derived_claims(self) -> Self:
        if tuple(m.file for m in self.manifest) != self.request.files:
            raise ValueError("Manifest must retain the complete ordered package inventory")
        if tuple(f.source_id for f in self.files) != tuple(f.source.source_id for f in self.request.files):
            raise ValueError("Assessments must retain every package file")
        for f in self.files:
            unique((c.check for c in f.geometry), "file geometry checks")
            if {c.check for c in f.geometry} != {"open_shells", "topology"}:
                raise ValueError("Every file must explicitly report both geometry checks")
            if f.unit_state != _unit_state(f.units):
                raise ValueError("Unit summary must retain uncertainty/conflicts")
            if f.inspection is not None:
                _validate_report(self.request, f.source_id, f.inspection)
        expected_deps = _dependencies(self.request, self.files)
        if self.dependencies != expected_deps or self.assembly_coverage != _coverage(self.manifest, expected_deps):
            raise ValueError("Dependency/coverage summary must retain missing references")
        if self.repair_proposals != _repairs(self.request, self.files):
            raise ValueError("Repairs must be separate proposals for reported failed checks")
        return self

    def assert_current(self, request: IntakeRequest) -> None:
        request = IntakeRequest.model_validate(request)
        if self.request.as_reference() != request.as_reference():
            raise ValueError("Stale intake: source/configuration/capability/settings/request changed")


@dataclass(frozen=True)
class PreservedIntake:
    """Runtime handoff. Persist these exact bytes alongside the JSON record."""
    result: IntakeResult
    originals: Mapping[str, bytes]

    def assert_current(self, request: IntakeRequest) -> None:
        reload_cad_intake(self.result.model_dump_json(), request, self.originals)


def _check_originals(request: IntakeRequest, originals: Mapping[str, bytes]) -> dict[str, bytes]:
    expected = {f.source.source_id: f.source for f in request.files if f.source.availability == "available"}
    if set(originals) != set(expected):
        raise ValueError("Original byte inventory must exactly match available sources")
    copied = dict(originals)
    for sid, source in expected.items():
        content = copied[sid]
        if not isinstance(content, bytes):
            raise TypeError("Originals must be immutable bytes")
        if sha256(content).hexdigest() != source.content_sha256:
            raise ValueError("Original bytes do not match source hash: " + sid)
    return copied


def _unchecked(check: CheckName, detail: str) -> GeometryCheck:
    return GeometryCheck(check=check, status="not_checked", method="unavailable",
                         scope="No geometry checked", checked_entities=0, issue_count=0, detail=detail)


def _unit_state(units: tuple[UnitEvidence, ...]) -> str:
    if not units:
        return "missing"
    scopes: dict[str, set[float]] = {}
    unknown = False
    for evidence in units:
        try:
            factor = normalize_quantity(Quantity(value=1.0, unit=evidence.unit, quantity_kind="length"), "mm").normalized.value
        except ValueError:
            unknown = True
            continue
        scopes.setdefault(evidence.scope, set()).add(factor)
    if any(len(factors) > 1 for factors in scopes.values()):
        return "conflicted"
    return "unrecognized" if unknown else "known"


def _detect(content: bytes) -> FormatFinding:
    head = content.lstrip()
    if head.startswith(b"ISO-10303-21;"):
        return FormatFinding(format="step_part21", basis="content_signature",
            detail="STEP Part 21 exchange header; schema, version and full syntax require a reader")
    if content.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        return FormatFinding(format="compound_container", basis="content_signature",
            detail="Compound-file container only; vendor/model format is unidentified")
    if content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return FormatFinding(format="zip_container", basis="content_signature",
            detail="ZIP container only; entries are not extracted or interpreted by intake")
    if len(content) >= 84 and len(content) == 84 + 50 * struct.unpack_from("<I", content, 80)[0]:
        return FormatFinding(format="stl_binary", basis="content_structure",
            detail="Binary STL triangle-count/byte-length structure; STL has no unique magic signature")
    if re.match(rb"solid(?:\s|$)", head) and b"facet" in content and b"endsolid" in content:
        return FormatFinding(format="stl_ascii", basis="content_structure",
            detail="ASCII STL grammar candidate; facet syntax is checked separately")
    return FormatFinding(format=None, basis="unidentified",
                         detail="No supported content signature; filename/extension is not a format decision")


class _MeshBudget(Exception):
    pass


def _triangles(content: bytes, format: str, limit: int) -> list[tuple]:
    triangles = []
    if format == "stl_binary":
        count = struct.unpack_from("<I", content, 80)[0]
        if count > limit:
            raise _MeshBudget
        if count == 0:
            raise ValueError("Empty STL has no geometry")
        for index in range(count):
            values = struct.unpack_from("<12fH", content, 84 + 50 * index)
            if not all(isfinite(v) for v in values[:12]):
                raise ValueError("STL contains non-finite coordinates/normals")
            triangles.append((values[3:6], values[6:9], values[9:12]))
        return triangles
    try:
        lines = [line.strip() for line in content.decode("ascii").splitlines() if line.strip()]
    except UnicodeDecodeError as exc:
        raise ValueError("ASCII STL contains non-ASCII bytes") from exc
    if len(lines) < 2 or not re.fullmatch(r"solid(?:\s.*)?", lines[0]) or not re.fullmatch(r"endsolid(?:\s.*)?", lines[-1]):
        raise ValueError("Malformed ASCII STL solid delimiters")
    body = lines[1:-1]
    if not body or len(body) % 7:
        raise ValueError("Malformed/empty ASCII STL facet grammar")
    if len(body) // 7 > limit:
        raise _MeshBudget
    for i in range(0, len(body), 7):
        facet = body[i:i+7]
        if facet[1] != "outer loop" or facet[5:] != ["endloop", "endfacet"]:
            raise ValueError("Malformed ASCII STL facet grammar")
        normal = facet[0].split()
        vertices = [line.split() for line in facet[2:5]]
        if len(normal) != 5 or normal[:2] != ["facet", "normal"] or any(len(v) != 4 or v[0] != "vertex" for v in vertices):
            raise ValueError("Malformed ASCII STL normal/vertex grammar")
        numbers = [float(v) for v in normal[2:] + [v for point in vertices for v in point[1:]]]
        if not all(isfinite(v) for v in numbers):
            raise ValueError("STL contains non-finite coordinates/normals")
        triangles.append((tuple(numbers[3:6]), tuple(numbers[6:9]), tuple(numbers[9:12])))
    return triangles


def _degenerate_triangle(a: tuple, b: tuple, c: tuple) -> bool:
    # Parsed finite floats are exact binary rationals. All denominators are
    # powers of two, so a common integer scale preserves their coordinates
    # exactly. Integer cross products avoid rounding, overflow and underflow;
    # this tests zero area without adding an engineering tolerance.
    ratios = tuple(value.as_integer_ratio() for point in (a, b, c) for value in point)
    denominator = max(d for _, d in ratios)
    coordinates = tuple(n * (denominator // d) for n, d in ratios)
    ab = tuple(coordinates[3+i] - coordinates[i] for i in range(3))
    ac = tuple(coordinates[6+i] - coordinates[i] for i in range(3))
    return (ab[1]*ac[2] == ab[2]*ac[1]
            and ab[2]*ac[0] == ab[0]*ac[2]
            and ab[0]*ac[1] == ab[1]*ac[0])


def _mesh_checks(triangles: list[tuple]) -> tuple[GeometryCheck, ...]:
    directed = Counter()
    faces = Counter()
    degenerate = 0
    for a, b, c in triangles:
        if _degenerate_triangle(a, b, c):
            degenerate += 1
        faces[tuple(sorted((a, b, c)))] += 1
        directed.update(((a, b), (b, c), (c, a)))
    edges = Counter()
    for (a, b), count in directed.items():
        edges[tuple(sorted((a, b)))] += count
    boundary = sum(count == 1 for count in edges.values())
    nonmanifold = sum(count > 2 for count in edges.values())
    orientation = sum(count == 2 and (directed[(a, b)] != 1 or directed[(b, a)] != 1)
                      for (a, b), count in edges.items())
    duplicate = sum(n-1 for n in faces.values())
    findings = (("open_shells", boundary, f"{boundary} boundary edges"),
                ("topology", degenerate+nonmanifold+orientation+duplicate,
                 f"{degenerate} degenerate facets, {nonmanifold} nonmanifold edges, {orientation} orientation conflicts, {duplicate} duplicate facets"))
    return tuple(GeometryCheck(check=check, status="failed" if count else "passed",
        method="exact-vertex STL mesh checks; no welding/repair",
        scope="All facets in this mesh; excludes self-intersections, vertex-link manifoldness and B-rep validity",
        checked_entities=len(triangles), issue_count=count, detail=detail) for check, count, detail in findings)


def _validate_report(request: IntakeRequest, sid: str, report: InspectionReport) -> None:
    assignment = next((r for r in request.readers if r.source_id == sid), None)
    source = next(f.source for f in request.files if f.source.source_id == sid)
    if assignment is None or source.availability != "available":
        raise ValueError("Inspection has no current available source/reader assignment")
    cap = assignment.capability
    expected = InspectionScope(request=request.as_reference(), source=_binding(source), reader=cap.reader)
    if report.scope != expected:
        raise ValueError("Stale or mismatched inspection scope")
    if report.format not in cap.formats or report.version not in cap.versions:
        raise ValueError("Inspection exceeds verified format/version capability")
    if report.units and "units" not in cap.checks:
        raise ValueError("Reader cannot claim units without capability")
    if report.dependency_inventory != "not_checked" and "dependencies" not in cap.checks:
        raise ValueError("Reader cannot claim dependency discovery without capability")
    if any(r.owner_source_id != sid for r in report.references):
        raise ValueError("Reader references must belong to the inspected file")
    if any(c.status != "not_checked" and c.check not in cap.checks for c in report.geometry):
        raise ValueError("Reader cannot claim unsupported geometry checks")


def _dependencies(request: IntakeRequest, files: tuple[FileAssessment, ...]) -> tuple[DependencyFinding, ...]:
    sources = {f.source.source_id: f.source for f in request.files}
    refs = list(request.required_references)
    refs.extend(RequiredReference(owner_source_id=f.source.source_id, reference=sid, target_source_id=sid)
                for f in request.files for sid in f.source.dependency_source_ids)
    refs.extend(r for f in files if f.inspection for r in f.inspection.references)
    collected = {}
    for ref in refs:
        key = (ref.owner_source_id, ref.reference)
        previous = collected.get(key)
        if previous is not None and previous.target_source_id is not None:
            if ref.target_source_id is not None and previous.target_source_id != ref.target_source_id:
                raise ValueError("Conflicting dependency mapping; explicit reconciliation required")
        else:
            # An unresolved declaration supplies no competing target. Keep the
            # unique explicit mapping; original declarations remain in request
            # and inspection evidence, including their unresolved values.
            collected[key] = ref
    findings = []
    for ref in collected.values():
        source = sources.get(ref.target_source_id)
        present = source is not None and source.availability == "available"
        findings.append(DependencyFinding(reference=ref,
            status="present" if present else "unresolved" if ref.target_source_id is None else "missing",
            target=_binding(source) if present else None))
    return tuple(findings)


def _coverage(manifest: tuple[FileManifest, ...], dependencies: tuple[DependencyFinding, ...]) -> str:
    return "incomplete" if any(not m.preserved for m in manifest) or any(d.status != "present" for d in dependencies) else "not_established"


def _repairs(request: IntakeRequest, files: tuple[FileAssessment, ...]) -> tuple[RepairProposal, ...]:
    sources = {f.source.source_id: f.source for f in request.files}
    return tuple(RepairProposal(source=_binding(sources[f.source_id]), check=c.check,
        suggestion="Review the reported geometry defect in the originating CAD tool. Any repair must be a separate revision, preserve the original and repeat intake.")
        for f in files for c in f.geometry if c.status == "failed")


def validate_cad_intake(request: IntakeRequest, originals: Mapping[str, bytes], *,
                        inspectors: Mapping[str, Inspector] | None = None) -> PreservedIntake:
    """Validate a caller-captured package; never open paths, extract or write files.

    Byte mappings use stable source IDs, not filenames. The caller owns durable
    original retention and trusted reader execution. A reader is invoked only
    through an explicit assignment, with a frozen request and read-only bytes.
    """
    request = IntakeRequest.model_validate(request)
    preserved = MappingProxyType(_check_originals(request, originals))
    inspectors = dict(inspectors or {})
    assigned = {r.capability.reader.record_id for r in request.readers}
    if set(inspectors) - assigned:
        raise ValueError("Unassigned inspector callback")
    over_budget = sum(len(b) for b in preserved.values()) > request.limits.max_bytes
    manifest = tuple(FileManifest(file=f, byte_count=len(preserved[f.source.source_id]) if f.source.source_id in preserved else None,
                                  preserved=f.source.source_id in preserved) for f in request.files)
    assessments = []
    for f in request.files:
        source = f.source
        sid = source.source_id
        units = (UnitEvidence(unit=source.declared_unit, scope="file", basis="declared", detail="Caller source declaration; no geometry rescaled"),) if source.declared_unit else ()
        geometry = tuple(_unchecked(c, "Verified geometry reader/check unavailable") for c in ("open_shells", "topology"))
        issues = []
        limitations = ["File checks do not establish complete assembly coverage or manufacturing feasibility"]
        inventory = "not_checked"
        inspection = None
        detection = FormatFinding(format=None, basis="unidentified", detail="Source unavailable or inspection budget exceeded")
        if sid not in preserved:
            issues.append(source.issue or "Source unavailable")
        elif over_budget:
            issues.append("Package byte budget exceeded; originals retained, format and geometry inspection not performed")
        else:
            content = preserved[sid]
            detection = _detect(content)
            if detection.format == "step_part21" and b"END-ISO-10303-21;" not in content:
                issues.append("STEP end marker missing; exchange file may be truncated")
            if detection.format in {"stl_ascii", "stl_binary"}:
                try:
                    geometry = _mesh_checks(_triangles(content, detection.format, request.limits.max_mesh_facets))
                    inventory = "complete_for_file"
                except _MeshBudget:
                    issues.append("Mesh facet budget exceeded; geometry not checked")
                except (ValueError, OverflowError) as exc:
                    issues.append("Malformed STL: " + str(exc))
                limitations.append("STL carries no authoritative length unit or assembly reference semantics; mesh checks exclude self-intersections and B-rep validity")
            assignment = next((r for r in request.readers if r.source_id == sid), None)
            if assignment is not None:
                cap = assignment.capability
                callback = inspectors.get(cap.reader.record_id)
                if callback is None:
                    issues.append("Assigned reader is unavailable")
                else:
                    scope = InspectionScope(request=request.as_reference(), source=_binding(source), reader=cap.reader)
                    try:
                        supplied = callback(InspectionInput(request, scope, cap, preserved))
                    except Exception as exc:
                        # A reader crash is an unchecked operation, never a passing check.
                        issues.append("Reader failed: " + type(exc).__name__)
                    else:
                        inspection = InspectionReport.model_validate(supplied)
                        _validate_report(request, sid, inspection)
                        if (detection.format in {"step_part21", "stl_ascii", "stl_binary"}
                                and inspection.format != detection.format):
                            raise ValueError("Reader format conflicts with content detection")
                        detection = FormatFinding(format=inspection.format, version=inspection.version,
                            basis="verified_reader", detail=cap.verification_basis)
                        units += inspection.units
                        inventory = inspection.dependency_inventory
                        # Do not replace a checked mesh defect with an adapter pass.
                        prior = {c.check: c for c in geometry}
                        for c in inspection.geometry:
                            if prior[c.check].status == "not_checked":
                                prior[c.check] = c
                            elif c.status != "not_checked" and c.status != prior[c.check].status:
                                issues.append("Reader/mesh discrepancy: " + c.check)
                                if c.status == "failed":
                                    prior[c.check] = c
                        geometry = tuple(prior[c] for c in ("open_shells", "topology"))
                        limitations.extend(inspection.limitations)
                        limitations.append("Reader geometry basis: " + cap.geometry_basis + "; no repair authorization")
        assessments.append(FileAssessment(source_id=sid, detection=detection, units=units,
            unit_state=_unit_state(units), dependency_inventory=inventory, geometry=geometry,
            inspection=inspection, issues=tuple(issues), limitations=tuple(limitations)))
    files = tuple(assessments)
    dependencies = _dependencies(request, files)
    diagnostics = []
    for f in files:
        messages = list(f.issues)
        if f.detection.format in {None, "compound_container", "zip_container"}:
            messages.append("Model format/version requires a verified reader; extensions are not sufficient")
        if f.unit_state != "known":
            messages.append("Length units: " + f.unit_state)
        if f.dependency_inventory != "complete_for_file":
            messages.append("Dependency discovery: " + f.dependency_inventory)
        messages.extend(c.check + ": " + c.status + "; " + c.detail for c in f.geometry if c.status != "passed")
        for message in messages:
            diagnostics.append(RunDiagnostic(code="cad_intake_gap", severity="warning", message=message,
                affected=(ScopeTarget(kind="source", target_id=f.source_id),), sources=(request.as_reference(),),
                scope="Source package intake only", recovery="Supply missing evidence or a verified scoped reader; rerun intake"))
    for dep in dependencies:
        if dep.status != "present":
            diagnostics.append(RunDiagnostic(code="cad_dependency_gap", severity="blocker",
                message=f"{dep.status}: {dep.reference.reference}",
                affected=(ScopeTarget(kind="source", target_id=dep.reference.owner_source_id),),
                sources=(request.as_reference(),), scope="Declared/discovered reference", recovery="Supply the exact dependency and an explicit source mapping"))
    result = IntakeResult(record_id=request.record_id + ":intake", revision=request.revision,
        request=request, manifest=manifest, files=files, dependencies=dependencies,
        repair_proposals=_repairs(request, files), assembly_coverage=_coverage(manifest, dependencies),
        diagnostics=tuple(diagnostics))
    return PreservedIntake(result, preserved)


def reload_cad_intake(serialized: str | bytes, request: IntakeRequest,
                      originals: Mapping[str, bytes]) -> PreservedIntake:
    """Verify a stored snapshot by replaying deterministic intake over originals.

    Captured reader reports retain their original evidence scope; this is not
    fresh reader execution or authentication of externally supplied evidence.
    """
    result = IntakeResult.model_validate_json(serialized)
    result.assert_current(request)
    reports = {f.source_id: f.inspection for f in result.files if f.inspection is not None}
    def replay(invocation: InspectionInput) -> InspectionReport:
        return reports[invocation.scope.source.source_id]
    inspectors = {r.capability.reader.record_id: replay for r in request.readers
                  if r.source_id in reports}
    regenerated = validate_cad_intake(request, originals, inspectors=inspectors)
    # Reader failures/unavailability cannot be replayed as fresh reports. Retain
    # historical diagnostics, but verify all successfully recorded output claims.
    if regenerated.result.fingerprint() != result.fingerprint():
        raise ValueError("Intake snapshot differs from replay; rerun with current readers")
    return PreservedIntake(result, regenerated.originals)
