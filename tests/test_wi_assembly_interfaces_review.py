"""Independent connection retrieval tests; actual STEP owners, synthetic native declarations."""
import numpy as np
import pytest

import test_wi_assembly_interfaces as samples
from work_instruction.assembly_contracts import EvidenceRecord, ReviewDecision, ScopeTarget


def test_rotated_requested_frame_projects_both_geometry_offsets_without_reinterpreting(tmp_path):
    data = samples.prepared(tmp_path, rotated=True, geometry_shift=(3., 7., 2.), translations=((10., 20., 0.), (10., 60., 0.)))
    original = {o.original.occurrence_id: o for o in data.scene.result.occurrences}
    target = next(iter(original.values())).original.world_transform
    query = data.request.queries[0].validated_replace(frame_id=target.child_frame_id)
    answer = samples.connections.query_connections(data.request.validated_replace(queries=(query,))).answers[0]
    world_to_target = np.linalg.inv(np.array(target.matrix).reshape(4, 4))
    for projected in answer.frames:
        source = original[projected.occurrence_id].world_geometry_pose
        expected = world_to_target @ np.array(source.matrix).reshape(4, 4)
        assert np.array(projected.requested_geometry_pose.matrix).reshape(4, 4) == pytest.approx(expected)
        assert projected.original_world_geometry_pose == source
    assert answer.pair_assessment == data.mating.result.kernel.pairs[0]


def test_unmapped_native_definition_participant_remains_partial_outside_geometry_scope(tmp_path):
    data = samples.prepared(tmp_path, native=True, participant_kind="definition", mating_scope=())
    result = samples.connections.query_connections(data.request)
    answer = result.answers[0]
    assert answer.pair_assessment is None
    assert not answer.geometric_connections
    assert len(answer.native_connections) == 1
    native = answer.native_connections[0]
    assert native.relevance == "partially_resolved"
    assert any(p.occurrence_id is None for p in native.original.participants)
    assert native.original in result.unassigned_native
    assert samples.field(answer, "native").status == "partial"
    assert samples.field(answer, "geometry").status == "unavailable"


@pytest.fixture(scope="module")
def separated_hardware(tmp_path_factory):
    return samples.prepared(tmp_path_factory.mktemp("connection-separated-hardware"), shape=samples.mating_samples.pin_and_hole(),
        translations=((0., 0., 0.), (100., 0., 0.)), with_hardware=True, with_locations=True)


def test_endpoint_location_and_axis_survive_without_a_pair_hardware_association(separated_hardware):
    data = separated_hardware
    answer = samples.connections.query_connections(data.request).answers[0]
    known = next(row for row in data.locations.result.locations.occurrences if row.axes)
    assert known.status == "no_association_in_checked_scope"
    assert not known.counterparts and known.coverage.association_evaluated
    assert known in answer.endpoint_locations
    assert not answer.associated_fasteners
    projected = tuple(axis for axis in answer.axes if axis.fastener_occurrence_id == known.occurrence_id)
    assert len(projected) == len(known.axes)
    for axis in projected:
        original = next(item for item in known.axes if item.feature_id == axis.feature_id)
        assert axis.original == original
        assert axis.origin_mm == pytest.approx(original.world.origin_mm)
        assert axis.direction == pytest.approx(original.world.direction)
    assert samples.field(answer, "locations").status == "partial"


def test_unrequested_endpoint_locations_and_axes_remain_empty(separated_hardware):
    data = separated_hardware
    query = data.request.queries[0].validated_replace(fields=("geometry",))
    answer = samples.connections.query_connections(data.request.validated_replace(queries=(query,))).answers[0]
    assert not answer.endpoint_locations
    assert not answer.associated_fasteners
    assert not answer.axes
    assert samples.field(answer, "locations").status == "not_requested"


@pytest.fixture(scope="module")
def overlay_case(tmp_path_factory):
    data = samples.prepared(tmp_path_factory.mktemp("connection-review-overlay"))
    ref = samples.scene_samples.matching_samples.ref
    proof, review_proof = ref("supplied-joining-declaration-source"), ref("recorded-engineering-review-evidence")
    context = data.request.context.validated_replace(dependencies=(*data.request.context.dependencies, proof, review_proof))
    query = data.request.queries[0].validated_replace(fields=("joining",))
    declaration = EvidenceRecord(record_id="external-joining", revision="4", context=context, source_status="declared", handoff_status="declared",
        claim="Previously supplied joining declaration; no physical validation claim", targets=tuple(ScopeTarget(kind="occurrence", target_id=o) for o in (query.occurrence_a, query.occurrence_b)),
        original_records=(proof,), owner_id="wi_reviewed_joining")
    review = ReviewDecision(record_id="recorded-review", revision="2", context=context, reviewer_id="fixture-reviewer", scope="engineering", outcome="accepted",
        targets=(declaration.as_reference(),), evidence=(review_proof,), explanation="Recorded decision supplied by its original owner")
    overlay = samples.connections.ReviewedJoiningOverlay(record_id="reviewed-overlay", revision="1", occurrence_ids=(query.occurrence_a, query.occurrence_b), declaration=declaration, review=review)
    request = data.request.validated_replace(context=context, queries=(query,), reviewed_joining=(overlay,))
    return request, overlay, proof


def test_reviewed_overlay_retains_exact_declaration_and_review_without_promotion(overlay_case):
    request, overlay, _ = overlay_case
    result = samples.connections.query_connections(request)
    answer = result.answers[0]
    assert answer.joining_overlays == (overlay,)
    assert samples.field(answer, "joining").status == "reported"
    assert not answer.geometric_connections and not answer.native_connections
    retained = answer.joining_overlays[0]
    assert retained.declaration.handoff_status == "declared"
    assert retained.authority == "separately_recorded_review_not_physical_validation"
    assert retained.review.release_authorized is False


def test_reviewed_overlay_rejects_missing_current_original_evidence(overlay_case):
    request, _, proof = overlay_case
    context = request.context.validated_replace(dependencies=tuple(r for r in request.context.dependencies if r.record_id != proof.record_id))
    with pytest.raises(ValueError, match="absent/stale"):
        request.validated_replace(context=context)


def test_reviewed_overlay_rejects_a_review_of_another_declaration_revision(overlay_case):
    _, overlay, _ = overlay_case
    wrong = overlay.declaration.validated_replace(revision="5").as_reference()
    review = overlay.review.validated_replace(targets=(wrong,))
    with pytest.raises(ValueError, match="stale|scope/revisions"):
        overlay.validated_replace(review=review)


def test_archived_topology_engine_cannot_be_rebound_to_current_scene(overlay_case):
    request, _, _ = overlay_case
    original = request.mating
    feature = original.request.features
    archived = feature.request.engine.validated_replace(ocp_version="archived-OCP-version")
    feature_request = feature.request.validated_replace(engine=archived)
    prior_feature = samples.features.FeatureResult(record_id=feature.record_id, revision=feature.revision,
        request=feature_request, executions=feature.executions, features=samples.features._derive(feature_request, feature.executions))
    mating_request = original.request.validated_replace(features=prior_feature, engine=original.request.engine.validated_replace(feature_engine=archived))
    prior_mating = samples.mating.MatingResult(record_id=original.record_id, revision=original.revision,
        request=mating_request, kernel=original.kernel, mating=samples.mating._derive(mating_request, original.kernel))
    references = {r.record_id: r for r in request.context.dependencies}
    references[prior_mating.record_id] = prior_mating.as_reference()
    context = request.context.validated_replace(dependencies=tuple(references.values()))
    assert prior_mating.request.features.request.engine != request.scene.request.engine.geometry
    with pytest.raises(ValueError):
        request.validated_replace(mating=prior_mating, context=context, reviewed_joining=())


def test_matching_stored_engine_stamps_allow_offline_evidence_retrieval(overlay_case, monkeypatch):
    request, _, _ = overlay_case
    query = request.queries[0].validated_replace(fields=("geometry",))
    request = request.validated_replace(queries=(query,), reviewed_joining=())

    def forbidden(*args, **kwargs):
        raise AssertionError("Stored evidence retrieval must not probe or execute the live CAD engine")

    monkeypatch.setattr(samples.features, "engine_stamp", forbidden)
    monkeypatch.setattr(samples.mating, "engine_stamp", forbidden)
    monkeypatch.setattr(samples.scene, "engine_stamp", forbidden)
    monkeypatch.setattr(samples.interpreter, "interpret_cad", forbidden)
    monkeypatch.setattr(samples.interpreter, "interpret_geometry", forbidden)
    result = samples.connections.query_connections(request)
    assert result.answers[0].geometric_connections
    assert samples.field(result.answers[0], "geometry").status == "reported"
