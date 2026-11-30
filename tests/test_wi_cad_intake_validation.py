"""Actual byte/mesh checks and explicitly synthetic native-reader contract tests."""
from hashlib import sha256
import json
from pathlib import Path
import struct

import pytest

import cad_intake_validation as intake
from work_instruction.assembly_contracts import ContractContext, RecordReference, SourceBinding, SourceRecord


TETRA = (
    ((0., 0., 0.), (0., 1., 0.), (1., 0., 0.)),
    ((0., 0., 0.), (1., 0., 0.), (0., 0., 1.)),
    ((0., 0., 0.), (0., 0., 1.), (0., 1., 0.)),
    ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)),
)
STEP = b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('SYNTHETIC_TEST'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;"


def ref(name):
    return RecordReference(record_id=name, revision="1", record_sha256=sha256(name.encode()).hexdigest())


def binary(triangles=TETRA, header=b"synthetic tetrahedron"):
    return header.ljust(80, b" ") + struct.pack("<I", len(triangles)) + b"".join(
        struct.pack("<12fH", 0., 0., 0., *(v for p in tri for v in p), 0) for tri in triangles)


def ascii_stl(triangles=TETRA):
    lines = ["solid synthetic"]
    for tri in triangles:
        lines.extend(["facet normal 0 0 0", "outer loop"])
        lines.extend("vertex " + " ".join(map(str, v)) for v in tri)
        lines.extend(["endloop", "endfacet"])
    return ("\n".join([*lines, "endsolid synthetic"]) + "\n").encode()


def request(contents=None, *, unit="mm", path="model.prt"):
    contents = {"model": binary()} if contents is None else contents
    files = []
    bindings = []
    for sid, data in contents.items():
        digest = sha256(data).hexdigest()
        source = SourceRecord(source_id=sid, revision="1", kind="cad", declared_format="caller-declared",
            location="captured-upload:" + sid, availability="available", content_sha256=digest, declared_unit=unit)
        files.append(intake.PackageFile(path=path if len(contents) == 1 else sid + ".prt", source=source))
        bindings.append(SourceBinding(source_id=sid, revision="1", content_sha256=digest))
    ctx = ContractContext(assembly_id="assembly", assembly_revision="1", request=ref("workflow-request"),
        sources=tuple(bindings), settings=(), dependencies=())
    req = intake.IntakeRequest(record_id="intake-request", revision="1", context=ctx, files=tuple(files),
        root_source_id=next(iter(contents)), declared_origin=intake.DeclaredOrigin(cad_system="declared system", version="v1"),
        selected_configuration="selected configuration")
    return req, contents


def with_reader(req, *, checks=("units", "dependencies", "open_shells", "topology"), formats=("step_part21",)):
    cap = intake.ReaderCapability(reader=ref("synthetic-reader"), formats=formats, versions=("synthetic-v1",),
        checks=checks, geometry_basis="original", verification_basis="Synthetic test descriptor; not a vendor acceptance test")
    return req.validated_replace(readers=(intake.ReaderAssignment(source_id=req.root_source_id, capability=cap),))


def report(invocation):
    return intake.InspectionReport(record_id="synthetic-report", revision="1", scope=invocation.scope,
        format="step_part21", version="synthetic-v1", dependency_inventory="complete_for_file",
        units=(intake.UnitEvidence(unit="mm", scope="file", basis="file", detail="Synthetic reader unit"),),
        geometry=tuple(intake.GeometryCheck(check=c, status="passed", method="synthetic reader",
            scope="Synthetic shape", checked_entities=1, issue_count=0, detail="Synthetic checked evidence")
            for c in ("open_shells", "topology")), limitations=("Synthetic contract test only",))


def run_reader(req, data, callback=report):
    return intake.validate_cad_intake(req, data, inspectors={"synthetic-reader": callback})


@pytest.mark.parametrize("builder,detected", [(binary, "stl_binary"), (ascii_stl, "stl_ascii")])
def test_closed_mesh_checks_and_exact_original_preservation(builder, detected):
    data = {"model": builder()}
    req, _ = request(data)
    before = data.copy()
    handoff = intake.validate_cad_intake(req, data)
    result = handoff.result
    assert handoff.originals == before == data
    assert result.manifest[0].file.source.content_sha256 == sha256(data["model"]).hexdigest()
    assert result.manifest[0].byte_count == len(data["model"])
    assert result.files[0].detection.format == detected
    assert all(c.status == "passed" and c.checked_entities == 4 for c in result.files[0].geometry)
    assert result.assembly_coverage == "not_established"
    assert result.files[0].dependency_inventory == "complete_for_file"
    assert not result.repair_proposals
    with pytest.raises(TypeError):
        handoff.originals["model"] = b"changed"
    data["model"] = b"changed caller dictionary"
    assert handoff.originals == before


@pytest.mark.parametrize("path", ["assembly.prt", "assembly.asm", "assembly.step", "assembly.stl"])
def test_extension_does_not_identify_native_format(path):
    req, data = request({"model": b"arbitrary unknown format"}, path=path)
    result = intake.validate_cad_intake(req, data).result
    assert result.files[0].detection.format is None
    assert all(c.status == "not_checked" for c in result.files[0].geometry)


@pytest.mark.parametrize("content,format", [(STEP, "step_part21"), (bytes.fromhex("D0CF11E0A1B11AE1") + b"x", "compound_container"),
    (b"PK\x03\x04unread archive", "zip_container")])
def test_content_signature_does_not_claim_geometry(content, format):
    req, data = request({"model": content})
    result = intake.validate_cad_intake(req, data).result
    assert result.files[0].detection.format == format
    assert all(c.status == "not_checked" for c in result.files[0].geometry)
    assert result.files[0].dependency_inventory == "not_checked"


def test_binary_header_solid_does_not_trigger_ascii_reader():
    req, data = request({"model": binary(header=b"solid misleading ASCII prefix")})
    assert intake.validate_cad_intake(req, data).result.files[0].detection.format == "stl_binary"


@pytest.mark.parametrize("triangles,failed", [(TETRA[:1], "open_shells"), (TETRA + (TETRA[0],), "topology"),
    ((TETRA[0][::-1], *TETRA[1:]), "topology"), (((TETRA[0][0],)*3,), "topology")])
def test_geometry_defects_and_separate_repair_proposals(triangles, failed):
    req, data = request({"model": binary(triangles)})
    before = data.copy()
    result = intake.validate_cad_intake(req, data).result
    check = next(c for c in result.files[0].geometry if c.check == failed)
    assert check.status == "failed" and check.issue_count > 0
    assert any(p.check == failed and p.disposition == "proposed_only" for p in result.repair_proposals)
    assert data == before
    assert all(p.source.content_sha256 == sha256(before["model"]).hexdigest() for p in result.repair_proposals)


@pytest.mark.parametrize("content", [ascii_stl().replace(b"outer loop", b"wrong loop", 1),
    ascii_stl().replace(b"vertex 0.0", b"vertex nan", 1), binary((((float("inf"), 0., 0.), *TETRA[0][1:]),)),
    binary(())])
def test_malformed_or_empty_mesh_cannot_pass(content):
    req, data = request({"model": content})
    assessment = intake.validate_cad_intake(req, data).result.files[0]
    assert all(c.status == "not_checked" for c in assessment.geometry)
    assert any("Malformed STL" in issue for issue in assessment.issues)


@pytest.mark.parametrize("change", ["missing", "extra", "hash", "mutable"])
def test_bytes_must_exactly_match_source_bindings(change):
    req, data = request()
    if change == "missing":
        data.clear()
    elif change == "extra":
        data["extra"] = b"x"
    elif change == "hash":
        data["model"] += b"changed"
    else:
        data["model"] = bytearray(data["model"])
    with pytest.raises((ValueError, TypeError)):
        intake.validate_cad_intake(req, data)


@pytest.mark.parametrize("path", ["../model.prt", "/absolute.prt", "C:/model.prt", "a\\model.prt", "a//model", "a/./model", "a./model"])
def test_package_paths_reject_ambiguous_or_external_locations(path):
    with pytest.raises(ValueError):
        request(path=path)


def test_case_colliding_package_paths_rejected():
    req, _ = request({"model": binary(), "second": binary()})
    with pytest.raises(ValueError):
        req.validated_replace(files=(req.files[0], req.files[1].validated_replace(path="MODEL.PRT")))


@pytest.mark.parametrize("unit,state", [(None, "missing"), ("mm", "known"), ("inch", "known"), ("unknown CAD unit", "unrecognized"), ("kg", "unrecognized")])
def test_units_preserve_declarations_and_never_default(unit, state):
    req, data = request(unit=unit)
    a = intake.validate_cad_intake(req, data).result.files[0]
    assert a.unit_state == state
    assert tuple(u.unit for u in a.units) == ((unit,) if unit else ())


def test_conflicting_file_units_retained():
    req, data = request({"model": STEP}, unit="inch")
    result = run_reader(with_reader(req), data).result
    assert result.files[0].unit_state == "conflicted"
    assert tuple(u.unit for u in result.files[0].units) == ("inch", "mm")


@pytest.mark.parametrize("target,status", [(None, "unresolved"), ("absent", "missing"), ("part", "present")])
def test_dependency_resolution_requires_exact_mapping(target, status):
    req, data = request({"model": STEP, "part": binary()})
    req = req.validated_replace(required_references=(intake.RequiredReference(owner_source_id="model",
        reference="vendor-reference/part.prt", target_source_id=target),))
    result = intake.validate_cad_intake(req, data).result
    assert result.dependencies[0].status == status
    assert result.assembly_coverage == ("not_established" if status == "present" else "incomplete")


def test_shared_source_dependencies_are_not_lost():
    req, data = request()
    source = req.files[0].source.validated_replace(dependency_source_ids=("missing-part",))
    req = req.validated_replace(files=(req.files[0].validated_replace(source=source),))
    result = intake.validate_cad_intake(req, data).result
    assert result.dependencies[0].status == "missing"
    assert result.assembly_coverage == "incomplete"
    assert any(d.code == "cad_dependency_gap" and d.severity == "blocker" for d in result.diagnostics)


def test_unavailable_root_retained_as_gap():
    req, data = request()
    source = req.files[0].source.validated_replace(availability="unavailable", content_sha256=None, issue="Root file missing")
    req = req.validated_replace(files=(req.files[0].validated_replace(source=source),), context=req.context.validated_replace(sources=()))
    result = intake.validate_cad_intake(req, {}).result
    assert not result.manifest[0].preserved and result.manifest[0].byte_count is None
    assert result.assembly_coverage == "incomplete"
    assert "Root file missing" in result.files[0].issues


@pytest.mark.parametrize("limit,value,reason", [("max_bytes", 1, "byte budget"), ("max_mesh_facets", 3, "facet budget")])
def test_budgets_retain_originals_and_unchecked_geometry(limit, value, reason):
    req, data = request()
    req = req.validated_replace(limits=req.limits.validated_replace(**{limit: value}))
    handoff = intake.validate_cad_intake(req, data)
    assert handoff.originals == data
    assert all(c.status == "not_checked" for c in handoff.result.files[0].geometry)
    assert any(reason in issue for issue in handoff.result.files[0].issues)


def test_reader_gets_exact_configuration_and_readonly_whole_package():
    req, data = request({"model": STEP, "part": binary()})
    req = with_reader(req)
    def reader(call):
        assert call.request == req
        assert call.request.selected_configuration == "selected configuration"
        assert call.originals == data
        with pytest.raises(TypeError):
            call.originals["part"] = b"changed"
        return report(call)
    result = run_reader(req, data, reader).result
    assert result.files[0].detection.basis == "verified_reader"
    assert result.files[0].inspection.scope.request == req.as_reference()


@pytest.mark.parametrize("mutation", ["scope", "version", "format", "owner", "check_capability", "unit_capability", "dependency_capability"])
def test_out_of_scope_or_unsupported_reader_claims_rejected(mutation):
    req, data = request({"model": STEP})
    checks = {"check_capability": ("units", "dependencies"), "unit_capability": ("dependencies", "open_shells", "topology"),
              "dependency_capability": ("units", "open_shells", "topology")}.get(mutation, ("units", "dependencies", "open_shells", "topology"))
    req = with_reader(req, checks=checks)
    def bad(call):
        r = report(call)
        if mutation == "scope":
            return r.validated_replace(scope=r.scope.validated_replace(request=ref("stale")))
        if mutation in {"version", "format"}:
            return r.validated_replace(**{mutation: "unsupported"})
        if mutation == "owner":
            return r.validated_replace(references=(intake.RequiredReference(owner_source_id="elsewhere", reference="missing"),))
        return r
    with pytest.raises(ValueError):
        run_reader(req, data, bad)


def test_reader_cannot_override_detected_format():
    req, data = request({"model": STEP})
    req = with_reader(req, formats=("native_test",))
    with pytest.raises(ValueError, match="conflicts"):
        run_reader(req, data, lambda call: report(call).validated_replace(format="native_test"))


@pytest.mark.parametrize("failure", ["missing", "raises"])
def test_unavailable_or_crashed_reader_is_not_success(failure):
    req, data = request({"model": STEP})
    req = with_reader(req)
    def crashed(call):
        raise RuntimeError("synthetic failure")
    result = (run_reader(req, data, crashed) if failure == "raises" else intake.validate_cad_intake(req, data)).result
    assert result.files[0].inspection is None
    assert all(c.status == "not_checked" for c in result.files[0].geometry)
    assert result.files[0].issues


def test_reader_discovered_missing_reference_blocks_coverage():
    req, data = request({"model": STEP})
    req = with_reader(req)
    def references(call):
        return report(call).validated_replace(references=(intake.RequiredReference(owner_source_id="model", reference="child.prt", target_source_id="absent"),))
    result = run_reader(req, data, references).result
    assert result.assembly_coverage == "incomplete"
    assert result.dependencies[0].status == "missing"


def test_byte_budget_does_not_invoke_reader():
    req, data = request({"model": STEP})
    req = with_reader(req).validated_replace(limits=intake.IntakeLimits(max_bytes=1))
    calls = []
    def reader(call):
        calls.append(call)
        return report(call)
    result = run_reader(req, data, reader).result
    assert not calls
    assert result.files[0].inspection is None


def test_truncated_step_is_explicit_and_unchecked():
    req, data = request({"model": b"ISO-10303-21;\nHEADER;"})
    result = intake.validate_cad_intake(req, data).result
    assert any("end marker missing" in s for s in result.files[0].issues)
    assert all(c.status == "not_checked" for c in result.files[0].geometry)


@pytest.mark.parametrize("field", ["revision", "content_sha256"])
def test_source_metadata_must_match_context(field):
    req, data = request()
    source = req.files[0].source.validated_replace(**{field: "2" if field == "revision" else "0" * 64})
    with pytest.raises(ValueError, match="context revision/hash"):
        req.validated_replace(files=(req.files[0].validated_replace(source=source),))


@pytest.mark.parametrize("status,entities,issues", [("passed", 0, 0), ("passed", 1, 1), ("failed", 1, 0),
    ("not_checked", 1, 0), ("not_checked", 0, 1)])
def test_geometry_status_cannot_invent_checked_work(status, entities, issues):
    with pytest.raises(ValueError):
        intake.GeometryCheck(check="topology", status=status, method="synthetic", scope="synthetic",
            checked_entities=entities, issue_count=issues, detail="synthetic")


def test_runtime_handoff_checks_claims_and_bytes():
    req, data = request()
    result = intake.validate_cad_intake(req, data).result
    # Trusted Pydantic construction/copy APIs are not a public intake boundary.
    forged = result.model_copy(update={"files": (result.files[0].model_copy(update={"detection":
        result.files[0].detection.validated_replace(format="invented")}),)})
    with pytest.raises(ValueError):
        intake.PreservedIntake(forged, data).assert_current(req)
    with pytest.raises(ValueError):
        intake.PreservedIntake(result, {"model": b"changed"}).assert_current(req)


def test_conflicting_dependency_maps_rejected():
    req, data = request({"model": STEP})
    req = with_reader(req).validated_replace(required_references=(intake.RequiredReference(owner_source_id="model", reference="child", target_source_id="first"),))
    with pytest.raises(ValueError, match="Conflicting dependency"):
        run_reader(req, data, lambda call: report(call).validated_replace(references=(intake.RequiredReference(owner_source_id="model", reference="child", target_source_id="second"),)))


def test_reader_pass_does_not_hide_mesh_failure():
    req, data = request({"model": binary(TETRA[:1])})
    req = with_reader(req, formats=("stl_binary",))
    result = run_reader(req, data, lambda call: report(call).validated_replace(format="stl_binary")).result
    assert result.files[0].geometry[0].status == "failed"
    assert any("discrepancy" in s for s in result.files[0].issues)
    assert result.repair_proposals


@pytest.mark.parametrize("with_native", [False, True])
def test_snapshot_replay_and_freshness(with_native):
    req, data = request({"model": STEP} if with_native else None)
    req = with_reader(req) if with_native else req
    handoff = run_reader(req, data) if with_native else intake.validate_cad_intake(req, data)
    reloaded = intake.reload_cad_intake(handoff.result.model_dump_json(), req, data)
    assert reloaded.result == handoff.result and reloaded.originals == data
    changed = req.validated_replace(selected_configuration="another configuration")
    with pytest.raises(ValueError, match="Stale"):
        reloaded.assert_current(changed)


@pytest.mark.parametrize("field", ["geometry", "detection", "manifest", "units", "repairs", "diagnostics"])
def test_tampered_snapshot_cannot_replay(field):
    req, data = request({"model": binary(TETRA[:1])}, unit=None)
    result = intake.validate_cad_intake(req, data).result
    payload = result.model_dump(mode="json")
    if field == "geometry":
        payload["files"][0]["geometry"][0].update(status="passed", issue_count=0)
        payload["repair_proposals"] = []
    elif field == "detection":
        payload["files"][0]["detection"]["format"] = "native_test"
    elif field == "manifest":
        payload["manifest"][0]["byte_count"] += 1
    elif field == "units":
        payload["files"][0]["unit_state"] = "known"
    elif field == "repairs":
        payload["repair_proposals"] = []
    else:
        payload["diagnostics"] = []
    with pytest.raises(ValueError):
        intake.reload_cad_intake(json.dumps(payload), req, data)


def test_schema_index_and_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root / "docs/CAD_INTAKE_AND_GEOMETRY_VALIDATION_INDEX.json").read_text(encoding="utf-8"))
    for entry in index["schemas"]:
        cls = getattr(intake, entry["class_name"])
        assert json.loads((root / entry["path"]).read_text(encoding="utf-8")) == cls.model_json_schema()
    example = index["examples"][0]
    req = intake.IntakeRequest.model_validate_json((root / example["path"]).read_text(encoding="utf-8"))
    data = (root / "examples/work_instruction/cad-intake-tetra.v1.stl").read_bytes()
    result = intake.validate_cad_intake(req, {"model": data}).result
    assert all(c.status == "passed" for c in result.files[0].geometry)
    assert result.assembly_coverage == "not_established"
