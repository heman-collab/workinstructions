"""Connection retrieval from real STEP owners; native declarations are fixtures."""
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import product
import json
from types import MappingProxyType
from uuid import uuid4

import pytest

cq = pytest.importorskip("cadquery")
import cad_feature_recognition as features
import cad_metadata_pmi as metadata
import cad_mating_analysis as mating
import cad_fastener_recognition as identification
import cad_fastener_locations as locations
import universal_cad_interpreter as interpreter
import test_wi_assembly_scene_adapter as scene_samples
import test_wi_cad_mating_analysis as mating_samples
import test_wi_cad_entry as coordinator_samples
import test_wi_cad_sequence_proposal as proposal_samples
from work_instruction import assembly_scene_adapter as scene
from work_instruction import assembly_interfaces as connections
from work_instruction import cad_entry as cad, cad_sequence_proposal as proposal, plan
from work_instruction.assembly_contracts import SettingsDependency
from work_instruction.planning_settings import resolve_settings
from run_records import RunManifest


def settings(*, budget=1000, diagnostic=False):
    overrides = [dict(key="query.max_evaluations",selection=dict(state="set",value=budget))]
    if diagnostic:
        overrides.extend(proposal_samples.settings().request.overrides)
    return resolve_settings(dict(project_source=scene_samples.matching_samples.ref("connection-policy"),overrides=overrides,
        consumers=[dict(consumer_id="wi_interfaces"),*([dict(consumer_id="wi_auto")] if diagnostic else [])]))


def context_for(base, snapshot, *records):
    refs = {r.record_id:r for r in base.dependencies}
    for record in records:
        if record is not None:
            refs[record.record_id] = record.as_reference()
    bindings = tuple(SettingsDependency(consumer_id=c.consumer_id,snapshot_sha256=snapshot.fingerprint(),
        relevant_settings_sha256=snapshot.for_consumer(c.consumer_id).relevant_fingerprint()) for c in snapshot.request.consumers)
    return base.validated_replace(settings=bindings,dependencies=tuple(refs.values()))


@dataclass
class Prepared:
    request: object
    scene: object
    features: object
    metadata: object
    mating: object | None
    identification: object | None
    locations: object | None


def prepared(tmp_path, *, with_mating=True, with_hardware=False, with_locations=False, native=False,
             mating_scope=None, mating_settings=None, snapshot=None, queries=None, **geometry_options):
    geometry_options.setdefault("shape",cq.Workplane().box(10,10,10))
    geometry_options.setdefault("translations",((0.,0.,0.),(0.,0.,10.)))
    if native:
        geometry_options.update(nested=True,declarations=True)
    sr, runtime = scene_samples.prepared(tmp_path,**geometry_options)
    snapshot = snapshot or settings()
    sr = sr.validated_replace(context=context_for(sr.context,snapshot))
    sp = scene.build_scene(sr,runtime)
    fr = features.FeatureRequest(record_id="connection-feature-request",revision="1",catalog=runtime.catalog.result,
        engine=features.engine_stamp(),placements=sr.placements)
    fp = features.build_part_features(fr,runtime.catalog)
    mr = metadata.MetadataRequest(record_id="connection-metadata-request",revision="1",adapter=runtime.catalog.structure.source.result)
    mp = metadata.build_cad_metadata(mr,runtime.catalog.structure.source)
    mate = None
    if with_mating or with_locations:
        mr = mating.MatingRequest(record_id="connection-mating-request",revision="1",features=fp.result,metadata=mp.result,
            engine=mating.engine_stamp(),settings=mating_settings or mating_samples.policy(),occurrence_ids=mating_scope)
        mate = mating.build_mating_analysis(mr,fp,mp)
    hardware = None
    if with_hardware or with_locations:
        hr = identification.FastenerRequest(record_id="connection-identification",revision="1",features=fp.result,metadata=mp.result,
            owner_sha256=identification.owner_stamp())
        hardware = identification.identify_fasteners(hr,fp,mp)
    located = None
    if with_locations:
        lr = locations.LocationRequest(record_id="connection-locations",revision="1",identification=hardware.result,mating=mate.result,
            owner_sha256=locations.owner_stamp())
        located = locations.locate_fasteners(lr,hardware,mate)
    ids = tuple(o.original.occurrence_id for o in sp.result.occurrences)
    world = sr.catalog.request.structure.request.world_frame_id
    if queries is None:
        queries = (connections.ConnectionQuery(query_id="pair",occurrence_a=ids[0],occurrence_b=ids[1],frame_id=world),)
    parents = tuple(p.result for p in (mate,hardware,located) if p is not None)
    context = context_for(sp.result.request.context,snapshot,sp.result,*parents)
    request = connections.ConnectionRequest(record_id="connection-request",revision="1",context=context,scene=sp.result,settings=snapshot,
        owner_sha256=connections.owner_stamp(),queries=queries,mating=mate.result if mate else None,
        identification=hardware.result if hardware else None,locations=located.result if located else None)
    return Prepared(request,sp,fp,mp,mate,hardware,located)


@pytest.fixture(scope="module")
def touching(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("connections-touching"))


@pytest.fixture(scope="module")
def hardware(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("connections-hardware"),shape=mating_samples.pin_and_hole(),
        translations=((0.,0.,0.),(0.,0.,0.)),with_hardware=True,with_locations=True)


def answer(sample):
    return connections.query_connections(sample.request).answers[0]


def field(answer, name):
    return next(f for f in answer.fields if f.field == name)


def test_actual_geometric_records_remain_original_candidates(touching):
    result = connections.query_connections(touching.request)
    item = result.answers[0]
    assert item.query == touching.request.queries[0]
    assert item.status == "answered"
    assert item.geometric_connections == touching.mating.result.mating.geometric_connections
    assert item.pair_assessment == touching.mating.result.kernel.pairs[0]
    assert item.geometric_connections
    assert all(c.authority == "geometric_candidate_only" and c.joint_type == "not_established" for c in item.geometric_connections)
    assert not item.joining_overlays
    assert field(item,"geometry").status in {"reported","partial"}


def test_retrieval_never_reimports_or_repeats_recognition(touching,monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError("Connection retrieval must not repeat CAD extraction or recognition")
    for owner, names in ((interpreter,("interpret_cad","interpret_geometry")),(features,("build_part_features","reload_part_features")),
        (mating,("build_mating_analysis","reload_mating_analysis")),(identification,("identify_fasteners","reload_fastener_identification")),
        (locations,("locate_fasteners","reload_fastener_locations"))):
        for name in names:
            monkeypatch.setattr(owner,name,forbidden)
    monkeypatch.setattr(cq.Assembly,"load",forbidden)
    monkeypatch.setattr(cq.importers,"importStep",forbidden)
    assert connections.query_connections(touching.request).answers[0].geometric_connections


def test_reverse_query_order_preserves_original_evidence_order(touching):
    first = touching.request.queries[0]
    reverse = first.validated_replace(query_id="reverse",occurrence_a=first.occurrence_b,occurrence_b=first.occurrence_a)
    request = touching.request.validated_replace(queries=(first,reverse))
    forward, backward = connections.query_connections(request).answers
    assert backward.query.occurrence_a == first.occurrence_b
    assert backward.geometric_connections == forward.geometric_connections
    assert backward.pair_assessment == forward.pair_assessment


def test_repeated_definition_instances_are_queried_by_exact_occurrence(tmp_path):
    data = prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,100.)))
    ordered = sorted(data.scene.result.occurrences,key=lambda o:o.original.world_transform.matrix[11])
    first,second,last = (o.original.occurrence_id for o in ordered)
    assert len({o.original.definition_id for o in ordered}) == 1
    world = data.request.queries[0].frame_id
    queries = (connections.ConnectionQuery(query_id="touching",occurrence_a=first,occurrence_b=second,frame_id=world),
        connections.ConnectionQuery(query_id="far",occurrence_a=first,occurrence_b=last,frame_id=world))
    result = connections.query_connections(data.request.validated_replace(queries=queries))
    assert result.answers[0].geometric_connections
    assert not result.answers[1].geometric_connections
    assert result.answers[1].pair_assessment.status == "screened_out"
    assert result.answers[1].issues or field(result.answers[1],"geometry").issues


def test_missing_owners_are_explicit_not_negative_connection_evidence(tmp_path):
    data = prepared(tmp_path,with_mating=False)
    item = answer(data)
    assert not item.geometric_connections and not item.native_connections and not item.associated_fasteners
    assert all(field(item,name).status == "not_supplied" for name in ("geometry","native","fasteners","locations"))
    assert item.status == "answered"


def test_native_declarations_remain_independent_of_zero_geometric_scope(tmp_path):
    data = prepared(tmp_path,native=True,mating_scope=())
    item = answer(data)
    assert not item.geometric_connections and item.pair_assessment is None
    assert len(item.native_connections) == 1
    original = data.mating.result.mating.declared_connections[0]
    assert item.native_connections[0].original == original
    assert item.native_connections[0].relevance == "contains_both"
    assert original.suppression == original.health == "unknown"
    assert field(item,"geometry").status in {"partial","unavailable","not_evaluated"}


def test_bounded_owner_coverage_is_not_promoted_to_complete_pair_analysis(tmp_path):
    data = prepared(tmp_path,mating_settings=mating_samples.policy(max_face_pairs=1))
    item = answer(data)
    assert item.pair_assessment.evaluated_face_pairs == 1
    assert item.pair_assessment.total_face_pairs > 1
    assert field(item,"geometry").status == "partial"
    assert item.pair_assessment == data.mating.result.kernel.pairs[0]


def test_location_parent_closure_supplies_exact_optional_owner_versions(hardware):
    request = hardware.request.validated_replace(mating=None,identification=None)
    item = connections.query_connections(request).answers[0]
    assert item.geometric_connections == answer(hardware).geometric_connections
    assert item.associated_fasteners == answer(hardware).associated_fasteners
    assert item.endpoint_fasteners == answer(hardware).endpoint_fasteners


def test_real_pin_hole_association_does_not_claim_installation_or_ownership(hardware):
    item = answer(hardware)
    assert item.endpoint_fasteners
    assert item.associated_fasteners
    for row in item.associated_fasteners:
        assert row in hardware.locations.result.locations.occurrences
        assert row.installed_engagement == "not_established"
        assert row.assembly_direction == row.torque == "not_inferred"
        assert row.contact_stack.ordered_member_ids is None
        assert row.contact_stack.retained_part_ids is None
        assert all(h.engagement == "not_established" for c in row.counterparts for h in c.candidate_holes)
    assert not item.joining_overlays


@pytest.mark.parametrize("second_plate_z,expected",[(4.,True),(50.,False)])
def test_third_fastener_is_returned_only_when_both_query_parts_are_associated(tmp_path,second_plate_z,expected):
    plate = cq.Workplane().box(20,20,4).faces(">Z").workplane().hole(6).val()
    shape = cq.Compound.makeCompound([plate,plate.translate((0.,0.,second_plate_z)),cq.Solid.makeCylinder(2.9,12,cq.Vector(0,0,-3))])
    data = prepared(tmp_path,shape=shape,translations=((0.,0.,0.),)*3,with_hardware=True,with_locations=True)
    pin = next(row for row in data.locations.result.locations.occurrences if any(c.category=="pin" for c in row.identification.candidates))
    endpoints = tuple(o.original.occurrence_id for o in data.scene.result.occurrences if o.original.occurrence_id!=pin.occurrence_id)
    query = data.request.queries[0].validated_replace(occurrence_a=endpoints[0],occurrence_b=endpoints[1])
    item = connections.query_connections(data.request.validated_replace(queries=(query,))).answers[0]
    assert (pin in item.associated_fasteners) is expected
    assert all(row.occurrence_id not in endpoints for row in item.associated_fasteners)
    if expected:
        assert pin.contact_stack.ordered_member_ids is pin.contact_stack.retained_part_ids is None
        assert pin.installed_engagement == "not_established"


def test_requested_occurrence_frame_transforms_geometry_once(touching):
    originals = sorted(touching.scene.result.occurrences,key=lambda o:o.original.world_transform.matrix[11])
    base, upper = originals
    frame = upper.original.world_transform.child_frame_id
    query = touching.request.queries[0].validated_replace(frame_id=frame)
    item = connections.query_connections(touching.request.validated_replace(queries=(query,))).answers[0]
    rows = {r.occurrence_id:r for r in item.frames}
    assert tuple(rows[base.original.occurrence_id].requested_geometry_pose.matrix[i] for i in (3,7,11)) == pytest.approx((0.,0.,-10.))
    assert tuple(rows[upper.original.occurrence_id].requested_geometry_pose.matrix[i] for i in (3,7,11)) == pytest.approx((0.,0.,0.))
    assert all(r.requested_frame_id == frame for r in item.frames)


def test_rotated_requested_frame_preserves_nonidentity_geometry_mapping(tmp_path):
    data = prepared(tmp_path,translations=((10.,20.,30.),(10.,20.,40.)),rotated=True,geometry_shift=(3.,7.,2.))
    lower,upper = sorted(data.scene.result.occurrences,key=lambda o:o.original.world_transform.matrix[11])
    query = data.request.queries[0].validated_replace(frame_id=upper.original.world_transform.child_frame_id)
    item = connections.query_connections(data.request.validated_replace(queries=(query,))).answers[0]
    frames = {p.occurrence_id:p for p in item.frames}
    assert tuple(frames[upper.original.occurrence_id].requested_geometry_pose.matrix[i] for i in (3,7,11)) == pytest.approx((3.,7.,2.))
    assert tuple(frames[lower.original.occurrence_id].requested_geometry_pose.matrix[i] for i in (3,7,11)) == pytest.approx((3.,7.,-8.))
    assert item.geometric_connections == data.mating.result.mating.geometric_connections


def test_requested_fastener_axes_retain_original_and_projected_frames(hardware):
    item = answer(hardware)
    assert item.axes
    for axis in item.axes:
        original = next(a for row in hardware.locations.result.locations.occurrences for a in row.axes if a.feature_id == axis.feature_id)
        assert axis.original == original
        assert axis.frame_id == item.query.frame_id
        assert axis.origin_mm == pytest.approx(original.world.origin_mm)
        assert axis.direction == pytest.approx(original.world.direction)


@pytest.mark.parametrize("fault",["unknown_occurrence","same_occurrence","unknown_frame","duplicate_query"])
def test_invalid_physical_identity_frame_and_duplicate_queries_are_rejected(touching,fault):
    query = touching.request.queries[0]
    with pytest.raises(ValueError):
        if fault == "unknown_occurrence": query = query.validated_replace(occurrence_a="invented")
        elif fault == "same_occurrence": query = query.validated_replace(occurrence_b=query.occurrence_a)
        elif fault == "unknown_frame": query = query.validated_replace(frame_id="invented-frame")
        touching.request.validated_replace(queries=(query,query) if fault == "duplicate_query" else (query,))


def test_stale_owner_source_context_and_settings_are_rejected(touching):
    req = touching.request
    stale = req.context.sources[0].validated_replace(revision="stale")
    with pytest.raises(ValueError):
        req.validated_replace(context=req.context.validated_replace(sources=(stale,*req.context.sources[1:])))
    with pytest.raises(ValueError):
        connections.query_connections(req.validated_replace(owner_sha256="0"*64))
    with pytest.raises(ValueError):
        req.validated_replace(settings=settings(budget=1))


def test_explicit_owner_cannot_replace_location_embedded_parent(hardware,touching):
    with pytest.raises(ValueError):
        hardware.request.validated_replace(mating=touching.mating.result)


def test_result_record_budget_rejects_whole_request_without_silent_evidence_truncation(touching):
    with pytest.raises(ValueError):
        connections.query_connections(touching.request.validated_replace(max_records=1))


def test_query_budget_retains_every_requested_answer_without_fabricated_work(tmp_path):
    data = prepared(tmp_path,snapshot=settings(budget=1))
    first = data.request.queries[0]
    request = data.request.validated_replace(queries=(first,first.validated_replace(query_id="second"),first.validated_replace(query_id="third")))
    result = connections.query_connections(request)
    assert tuple(a.query.query_id for a in result.answers) == ("pair","second","third")
    assert tuple(a.status for a in result.answers) == ("answered","budget_exhausted","budget_exhausted")
    for item in result.answers[1:]:
        assert not item.geometric_connections and not item.native_connections and not item.associated_fasteners
        assert all(f.status == ("not_evaluated" if f.field in item.query.fields else "not_requested") for f in item.fields)


def test_unrequested_fields_are_explicit_and_do_not_leak_other_channels(hardware):
    query = hardware.request.queries[0].validated_replace(fields=("geometry",))
    item = connections.query_connections(hardware.request.validated_replace(queries=(query,))).answers[0]
    assert item.geometric_connections
    assert not item.native_connections and not item.endpoint_fasteners and not item.associated_fasteners and not item.axes
    assert all(field(item,name).status == "not_requested" for name in ("native","fasteners","locations"))


def test_result_reload_rejects_tampered_evidence_or_request(touching):
    result = connections.query_connections(touching.request)
    assert connections.reload_connections(result.model_dump_json(),touching.request) == result
    raw = result.model_dump(mode="json")
    raw["answers"][0]["geometric_connections"] = []
    with pytest.raises(ValueError):
        connections.reload_connections(json.dumps(raw),touching.request)
    with pytest.raises(ValueError):
        connections.reload_connections(result.model_dump_json(),touching.request.validated_replace(revision="new"))


def test_owner_payload_retains_complete_uncertainty_and_source_evidence(touching):
    result = connections.query_connections(touching.request)
    payload = connections.owner_payload(result,touching.request)
    restored = connections.ConnectionResult.model_validate_json(payload.data_json)
    assert restored == result
    assert restored.answers[0].fields == result.answers[0].fields
    assert restored.answers[0].issues == result.answers[0].issues
    assert result.as_reference() in payload.evidence


class CoordinatorCase:
    """Real coordinator owners through source scene, connection retrieval and diagnostics."""
    def __init__(self,tmp_path,*,diagnostic=False,modify_query=None):
        self.case = scene_samples.CoordinatorCase(tmp_path)
        self.modify_query = modify_query
        base = self.case
        self.calls = []
        # Exact current source catalogue; no kernel work occurs inside the query provider.
        fr = features.FeatureRequest(record_id="coordinator-feature-request",revision="1",catalog=base.runtime.catalog.result,
            engine=features.engine_stamp(),placements=base.scene_request.placements)
        fp = features.build_part_features(fr,base.runtime.catalog)
        mr = metadata.MetadataRequest(record_id="coordinator-metadata-request",revision="1",adapter=base.runtime.catalog.structure.source.result)
        mp = metadata.build_cad_metadata(mr,base.runtime.catalog.structure.source)
        mr = mating.MatingRequest(record_id="coordinator-mating-request",revision="1",features=fp.result,metadata=mp.result,
            engine=mating.engine_stamp(),settings=mating_samples.policy())
        self.mating = mating.build_mating_analysis(mr,fp,mp)
        original_config = base.config
        base.config = base.config.validated_replace(stages=cad.stage_scope("diagnostic_proposal" if diagnostic else "connections"))
        refs = {r.record_id:r for r in base.request.evidence if r.record_id!=original_config.record_id}
        refs[base.config.record_id] = base.config.as_reference()
        refs[self.mating.result.record_id] = self.mating.result.as_reference()
        configured = base.request.settings
        if diagnostic:
            policy = proposal_samples.settings().request
            configured = configured.validated_replace(project_source=policy.project_source,overrides=policy.overrides)
        base.request = base.request.validated_replace(instruction=base.request.instruction.validated_replace(run_id="connection-"+uuid4().hex),
            evidence=tuple(refs.values()),settings=configured)
        base.settings = resolve_settings(base.request.settings)
        base.context = plan._context(base.request,base.settings)
        base.scene_request = base.scene_request.validated_replace(context=base.context)
        base.bom_result = base.bom_result.validated_replace(context=base.context)
        owners = dict(base.coordinator.services.owners)
        owners["wi_interfaces"] = connections.bind_connection_query(self.provide)
        if diagnostic:
            owners["wi_auto"] = proposal.bind_cad_proposals(self.proposal_request,input_adapter_revision="connection-test-world-bounds-1")
        base.coordinator = cad.AssemblyPlanningCoordinator(base.config,cad.CadServices(owners))
        input_paths = tuple(str(tmp_path/("captured-"+sid+".source")) for sid in base.sources)
        base.store.create_run(RunManifest(run_id=base.request.instruction.run_id,invocation_id=uuid4().hex,created_at=datetime.now(timezone.utc),
            context=base.context,effective_settings=plan.record_reference(base.settings,"effective-settings",base.settings.schema_version),
            code_revision="connection-query-integration",schema_versions=(dict(component="cad",version=cad.VERSION),),runtime_versions=base.config.runtime_versions,
            input_paths=input_paths,requested_profile="diagnostic"))

    def provide(self,invocation):
        self.calls.append(invocation)
        call = invocation.call
        source_owner = next(d for d in call.dependencies if d.owner_id=="wi_scene")
        source = scene.SceneResult.model_validate_json(next(p.data_json for p in source_owner.payloads if p.owner_schema=="planning-scene/1"))
        ids = tuple(o.original.occurrence_id for o in source.occurrences)
        query = connections.ConnectionQuery(query_id="coordinator-pair",occurrence_a=ids[0],occurrence_b=ids[1],
            frame_id=source.request.catalog.request.structure.request.world_frame_id)
        request = connections.ConnectionRequest(record_id="coordinator-connections",revision="1",context=call.context,scene=source,
            settings=call.settings,owner_sha256=connections.owner_stamp(),queries=(query,),mating=self.mating.result)
        return self.modify_query(invocation,request) if self.modify_query else request

    def proposal_request(self,invocation):
        call = invocation.call
        source_owner = next(d for d in call.dependencies if d.owner_id=="wi_scene")
        source = scene.SceneResult.model_validate_json(next(p.data_json for p in source_owner.payloads if p.owner_schema=="planning-scene/1"))
        connection_owner = next(d for d in call.dependencies if d.owner_id=="wi_interfaces")
        geometry = {g.definition_id:g for g in source.geometry}
        envelopes = []
        for item in source.occurrences:
            record = geometry[item.original.definition_id]
            bounds = invocation.geometry[record.resource_id].BoundingBox()
            corners = product((bounds.xmin,bounds.xmax),(bounds.ymin,bounds.ymax),(bounds.zmin,bounds.zmax))
            matrix = item.world_geometry_pose.matrix
            world_points = [tuple(sum(matrix[4*r+k]*point[k] for k in range(3))+matrix[4*r+3] for r in range(3)) for point in corners]
            envelopes.append(proposal.OccurrenceEnvelope(occurrence_id=item.original.occurrence_id,
                bounds=proposal.Bounds(minimum=tuple(min(p[i] for p in world_points) for i in range(3)),
                    maximum=tuple(max(p[i] for p in world_points) for i in range(3))),evidence=source_owner.as_reference()))
        return proposal.ProposalRequest(record_id="connection-diagnostic",revision="1",context=call.context,model=call.planning_model,
            frame_id=source.request.catalog.request.structure.request.world_frame_id,envelopes=tuple(envelopes),
            units=tuple(proposal.UnitHypothesis(unit_id=o.occurrence_id,occurrence_ids=(o.occurrence_id,),evidence=(call.planning_model.as_reference(),),
                assumption="Explicit single-occurrence diagnostic hypothesis; not an independent build") for o in call.planning_model.inputs.occurrences),
            interfaces=(connection_owner.as_reference(),),settings=call.settings,directions=("+z",))

    def run(self,*args,**kwargs):
        return self.case.run(*args,**kwargs)


def test_actual_coordinator_connection_stage_preserves_model_and_uncertainty(tmp_path):
    case = CoordinatorCase(tmp_path)
    response = case.run()
    report = coordinator_samples.report(response)
    assert response.result.outcome == "succeeded", report.findings
    source_owner = next(s.result for s in report.stages if s.stage_id=="scene")
    connection_owner = next(s.result for s in report.stages if s.stage_id=="connections")
    result = connections.ConnectionResult.model_validate_json(connection_owner.payloads[0].data_json)
    assert result.request.scene.model == source_owner.scene
    assert not connection_owner.model_update
    assert not source_owner.scene.joints
    assert result.answers[0].query.query_id == "coordinator-pair"
    assert field(result.answers[0],"fasteners").status == "not_supplied"
    assert not response.result.recipe and not response.result.coverage


def test_actual_diagnostic_handoff_keeps_connection_owner_uncertainty_verbatim(tmp_path):
    case = CoordinatorCase(tmp_path,diagnostic=True)
    prepared_response = case.run()
    assert prepared_response.result.outcome == "succeeded", coordinator_samples.report(prepared_response).findings
    response = case.run("plan",prepared_response)
    report = coordinator_samples.report(response)
    assert response.result.outcome == "succeeded", report.findings
    connection_owner = next(s.result for s in report.stages if s.stage_id=="connections")
    diagnostic_owner = next(s.result for s in report.stages if s.stage_id=="diagnostic_proposal")
    result = proposal.ProposalResult.model_validate_json(diagnostic_owner.payloads[0].data_json)
    assert result.request.interface_records == connection_owner.payloads
    assert result.interface_assessment == "owner_records_retained"
    connection = connections.ConnectionResult.model_validate_json(result.request.interface_records[0].data_json)
    assert field(connection.answers[0],"locations").status == "not_supplied"
    assert not result.release_authorized and result.physical_validation == "not_assessed"


def test_coordinator_rejects_connection_provider_from_another_instruction(tmp_path):
    def changed(invocation,request):
        return request.validated_replace(context=request.context.validated_replace(request=scene_samples.matching_samples.ref("other-instruction")))
    case = CoordinatorCase(tmp_path,modify_query=changed)
    response = case.run()
    report = coordinator_samples.report(response)
    assert response.result.outcome == "failed"
    assert next(s for s in report.stages if s.stage_id=="connections").result is None

