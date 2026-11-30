"""Base input normalization reuses owner evidence and keeps physical gaps explicit."""
import json
from functools import lru_cache

import pytest
from work_instruction import joining_support_bridge as base
from work_instruction import reviewed_joining_bridge as joining
import test_wi_reviewed_joining_bridge as handoff_samples
import test_wi_joining_tooling_requirements as samples


@lru_cache(maxsize=4)
def request(*, gravity=True, properties=False):
    handoff_request = handoff_samples.request()
    handoff = joining.prepare_joining_handoff(handoff_request)
    connection = handoff.validation.request.connections
    scene = connection.request.scene
    frame = scene.model.frames[0].frame_id
    g = base.GravityInput(magnitude=samples.measurement("gravity", frame, 9810., role="gravity_magnitude", unit="mm/s**2", kind="acceleration"),
        frame_id=frame, direction=(0., 0., -1.), evidence=(samples.ref("gravity-source"),)) if gravity else None
    context = samples.context_for(handoff.request.context, handoff, scene, g)
    physical = None
    if properties:
        physical, context = physical_snapshot(connection, context)
        context = samples.context_for(context, physical)
    return base.BaseInputRequest(record_id="base-input-request", revision="1", context=context, scene=scene,
        joining=handoff, properties=physical, gravity=g, analysis_frame_id=frame, settings=connection.request.settings, engine=base.engine_stamp())


def physical_snapshot(connection, context):
    """Owner-derived sourced masses with explicitly unavailable kernel geometry.

    No synthetic solids are presented as source geometry. This verifies that
    missing mass distribution is retained alongside usable declared mass.
    """
    owner = base.physical_owner
    features = connection.request.mating.request.features
    metadata = connection.request.mating.request.metadata
    declarations = tuple(owner.PhysicalDeclaration(subject=owner.Subject(kind="occurrence", target_id=o.original.occurrence_id),
        observation=samples.measurement(o.original.occurrence_id+":mass", o.original.occurrence_id, 2000., role="mass", unit="g", kind="mass")) for o in connection.request.scene.occurrences)
    context = samples.context_for(context, features, metadata, tuple(d.observation for d in declarations))
    refs = {r.record_id:r for r in context.dependencies}
    for d in declarations: refs[d.observation.record_id] = d.observation.as_reference()
    context = context.validated_replace(dependencies=tuple(refs.values()))
    engine = owner.engine_stamp().validated_replace(geometry=features.request.engine)
    original = owner.PropertyRequest(record_id="synthetic-mass-property-input", revision="1", context=context,
        features=features, metadata=metadata, engine=engine, declarations=declarations)
    kernel = owner.KernelReport(definitions=tuple(owner.KernelProperties(definition_id=d.definition.definition_id,
        feature_geometry=features.as_reference(), status="unavailable", local_bounds=None, volume_mm3=None, centroid_mm=None,
        central_geometric_inertia_mm5=None, solid_count=0, checked_solid_pairs=0, total_solid_pairs=0,
        issues=("Reference fixture intentionally has no executed mass-distribution geometry",)) for d in sorted(features.request.catalog.catalog.definitions, key=lambda d:d.definition.definition_id)),
        input_imports=0, definition_registries_checked=0)
    return owner.PropertyResult(record_id=original.record_id+":properties", revision="1", request=original, kernel=kernel,
        properties=owner._derive(original, kernel)), context


def test_missing_inputs_are_precise_and_original_scene_and_joining_are_reused():
    req = request()
    result = base.prepare_base_inputs(req)
    assert result.status == "missing_or_conflicting_inputs"
    assert {i.code for i in result.issues} >= {"physical_properties", "load_transfer", "fixture_context", "workplace_context", "analysis_settings"}
    assert result.request.scene == req.scene and result.request.joining == req.joining
    assert all(o.original in req.scene.occurrences and o.mass_kg is None and o.centre_of_mass is None for o in result.occurrences)


def test_gravity_unit_conversion_preserves_original_value_and_direction():
    req = request()
    result = base.prepare_base_inputs(req)
    assert result.gravity_conversion.quantity.original.value == 9810.
    assert result.gravity_conversion.quantity.normalized.value == 9.81
    assert result.request.gravity.direction == (0., 0., -1.)
    assert not any(i.code.startswith("gravity") for i in result.issues)


def test_missing_gravity_is_not_defaulted():
    result = base.prepare_base_inputs(request(gravity=False))
    assert result.gravity_conversion is None and any(i.code == "gravity" for i in result.issues)


@pytest.mark.parametrize("changes,code", [({"direction":(0.,0.,0.)}, "gravity_direction"), ({"frame_id":"other-frame"}, "gravity_frame"), ({"evidence":()}, "gravity_direction")])
def test_invalid_gravity_remains_an_explicit_input_gap(changes, code):
    req = request()
    req = req.validated_replace(gravity=req.gravity.validated_replace(**changes))
    assert any(i.code == code for i in base.prepare_base_inputs(req).issues)


def test_declared_mass_is_reused_without_inventing_distribution_or_material():
    req = request(properties=True)
    result = base.prepare_base_inputs(req)
    assert all(r.mass_kg.value == 2. and r.mass_kg.unit == "kilogram" for r in result.occurrences)
    assert all(r.centre_of_mass is None for r in result.occurrences)
    assert {i.code for i in result.issues} >= {"mass_distribution", "material"}
    assert result.request.properties == req.properties


def test_stale_context_sources_and_unknown_frames_are_rejected():
    req = request()
    with pytest.raises(ValueError): req.validated_replace(context=req.context.validated_replace(dependencies=()))
    with pytest.raises(ValueError): req.validated_replace(analysis_frame_id="unknown")
    with pytest.raises(ValueError): req.validated_replace(context=req.context.validated_replace(sources=()))


def test_reviewed_connectivity_is_not_rigid_load_transfer():
    req = request()
    joint = req.joining.joints[0]
    assumption = base.LoadTransferAssumption(record_id="load-transfer", revision="1", joint_id=joint.joint_id, specification=joint.specification,
        behavior="declared_rigid", basis="Supplied engineering assumption", evidence=(samples.ref("transfer-evidence"),))
    context = samples.context_for(req.context, assumption)
    result = base.prepare_base_inputs(req.validated_replace(load_transfer=(assumption,), context=context))
    assert any(i.code == "load_transfer_applicability" for i in result.issues)
    with pytest.raises(ValueError): assumption.validated_replace(behavior="owner_verified_rigid")


def test_stale_property_owner_is_rejected_without_running_the_kernel():
    req = request(properties=True)
    with pytest.raises(ValueError): req.validated_replace(engine=req.engine.validated_replace(physical_owner_sha256="0"*64))


def test_no_recognition_validation_or_property_owner_dispatch(monkeypatch):
    req = request()
    def forbidden(*args, **kwargs): raise AssertionError("Intake must reuse owner evidence")
    monkeypatch.setattr(joining, "prepare_joining_handoff", forbidden)
    monkeypatch.setattr(joining.validator, "validate_joining", forbidden)
    monkeypatch.setattr(base.physical_owner, "build_physical_properties", forbidden)
    monkeypatch.setattr(base.scene_owner, "build_scene", forbidden)
    assert base.prepare_base_inputs(req).request == req


def test_replay_rejects_hidden_gaps_and_stale_gravity():
    req = request()
    result = base.prepare_base_inputs(req)
    assert base.reload_base_inputs(result.model_dump_json(), req) == result
    forged = result.model_dump(mode="json")
    forged["issues"] = []
    with pytest.raises(ValueError): base.BaseInputResult.model_validate_json(json.dumps(forged))
    with pytest.raises(ValueError): base.reload_base_inputs(result.model_dump_json(), req.validated_replace(gravity=None))
