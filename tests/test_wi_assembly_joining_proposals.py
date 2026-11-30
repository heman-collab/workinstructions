"""Joining drafts from actual connection owners; source BOM/native semantics are fixtures."""
from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest

cq = pytest.importorskip("cadquery")
import cad_feature_recognition as features
import cad_fastener_recognition as identification
import cad_fastener_locations as locations
import cad_mating_analysis as mating
import universal_cad_interpreter as interpreter
import test_wi_assembly_interfaces as connection_samples
import test_wi_cad_fastener_recognition as fastener_samples
from work_instruction import assembly_interfaces as connections
from work_instruction import assembly_joining_proposals as joining
from work_instruction import cad_entry as cad, plan
from run_records import RunManifest


def request_from(connection_result):
    return joining.JoiningRequest(record_id="joining-request",revision="1",context=connection_result.request.context,
        connections=connection_result,bom=connection_result.request.scene.request.matching.request.bom,
        settings=connection_result.request.settings,engine=joining.engine_stamp())


def prepared(tmp_path,**options):
    sample = connection_samples.prepared(tmp_path,**options)
    return request_from(connections.query_connections(sample.request)),sample


def methods(result):
    return {h.method for p in result.proposals for h in p.hypotheses}


@pytest.fixture(scope="module")
def contact(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("joining-contact"))


@pytest.fixture(scope="module")
def matched_bolt(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("joining-bolt-description"),
        specs=[dict(number="P1",name="Bolt M6",quantity=2.,unit="each",basis="per_assembly")])


@pytest.fixture(scope="module")
def pin_hole(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("joining-pin-hole"),shape=connection_samples.mating_samples.pin_and_hole(),
        translations=((0.,0.,0.),(0.,0.,0.)),with_hardware=True,with_locations=True)


def test_matched_current_bom_role_supports_only_unconfirmed_fastening_draft(matched_bolt):
    req,sample = matched_bolt
    assert sample.scene.result.request.catalog.request.bom is None
    result = joining.propose_joining(req)
    assert "mechanical_fastening" in methods(result)
    proposal = result.proposals[0]
    assert proposal.status == "draft_hypotheses"
    assert set(proposal.pair_occurrence_ids) == {req.connections.answers[0].query.occurrence_a,req.connections.answers[0].query.occurrence_b}
    assert proposal.original_answers == req.connections.answers
    eligible = [h for h in proposal.hardware if "bolt" in h.eligible_categories]
    assert eligible
    for hardware in eligible:
        assert hardware.bom_role.categories == ("bolt",)
        assert hardware.allocation == "unresolved"
        assert hardware.occurrence_id in sample.scene.result.model.occurrence_ids()
    for hypothesis in proposal.hypotheses:
        assert hypothesis.status == "unconfirmed"
        assert hypothesis.unresolved_specifications
        assert hypothesis.evidence
    assert proposal.unresolved_specifications
    assert proposal.selected_method is None and not proposal.engineering_validated
    assert not result.coverage.complete_assembly_joining


def test_planar_contact_alone_does_not_select_weld_bolt_or_joining_method(contact):
    req,_ = contact
    assert req.connections.answers[0].geometric_connections
    result = joining.propose_joining(req)
    assert not methods(result)
    assert result.proposals[0].status == "unresolved"
    assert result.proposals[0].unresolved_specifications
    assert result.proposals[0].original_answers == req.connections.answers


def test_cylindrical_fit_is_a_hypothesis_without_fit_class_or_engagement(pin_hole):
    req,sample = pin_hole
    result = joining.propose_joining(req)
    hypotheses = [h for p in result.proposals for h in p.hypotheses if h.method=="cylindrical_fit"]
    assert hypotheses
    assert "mechanical_fastening" not in methods(result)
    for hypothesis in hypotheses:
        assert hypothesis.status == "unconfirmed"
        assert hypothesis.unresolved_specifications
        assert hypothesis.authority == "candidate_method_not_validated_specification_or_feasibility"
        assert set(hypothesis.occurrence_ids) == {req.connections.answers[0].query.occurrence_a,req.connections.answers[0].query.occurrence_b}
    assert all(row.installed_engagement == "not_established" for row in sample.locations.result.locations.occurrences)


@pytest.mark.parametrize("description",["bolt hole","not a bolt"])
def test_misleading_or_negated_bom_text_is_not_hardware_role(tmp_path,description):
    req,_ = prepared(tmp_path,specs=[dict(number="P1",name=description,quantity=2.,unit="each",basis="per_assembly")])
    result = joining.propose_joining(req)
    assert "mechanical_fastening" not in methods(result)
    assert not any("bolt" in h.eligible_categories for p in result.proposals for h in p.hardware)


def test_ambiguous_bom_association_is_not_upgraded_by_bolt_description(tmp_path):
    rows = [dict(number="P1",name="Bolt M6",quantity=2.,unit="each",basis="per_assembly"),
        dict(number="P1",name="Screw M6",quantity=2.,unit="each",basis="per_assembly")]
    req,_ = prepared(tmp_path,specs=rows)
    assert all(m.status=="ambiguous" for m in req.connections.request.scene.request.matching.matching.occurrences)
    result = joining.propose_joining(req)
    assert "mechanical_fastening" not in methods(result)
    assert all(not h.eligible_categories for p in result.proposals for h in p.hardware)


def test_geometry_only_bolt_shape_does_not_establish_primary_hardware_role(tmp_path):
    shape = fastener_samples.head_shape()
    req,sample = prepared(tmp_path,shape=shape,translations=((0.,0.,0.),(0.,0.,16.)),with_hardware=True,with_locations=True)
    assert any(c.category in {"bolt","screw"} for row in sample.identification.result.fasteners.occurrences for c in row.candidates)
    result = joining.propose_joining(req)
    assert "mechanical_fastening" not in methods(result)
    assert any(h.identification is not None for p in result.proposals for h in p.hardware)
    assert all(h.allocation == "unresolved" for p in result.proposals for h in p.hardware)


def test_native_mate_alone_is_retained_without_inventing_manufacturing_method(tmp_path):
    req,_ = prepared(tmp_path,native=True,mating_scope=())
    assert req.connections.answers[0].native_connections and not req.connections.answers[0].geometric_connections
    result = joining.propose_joining(req)
    assert not methods(result)
    assert result.proposals[0].native_memberships == req.connections.answers[0].native_connections
    assert result.proposals[0].status == "unresolved"


def test_multipart_native_membership_is_not_flattened_into_pair_joint(tmp_path,monkeypatch):
    # The reusable connection fixture selects a two-node nested-tree variant.
    # This fixture instead declares three independent source roots in one mate.
    original = connection_samples.mating_samples.prepared
    def three_roots(*args,**kwargs):
        kwargs["nested"] = False
        return original(*args,**kwargs)
    monkeypatch.setattr(connection_samples.mating_samples,"prepared",three_roots)
    req,_ = prepared(tmp_path,native=True,mating_scope=(),translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,20.)))
    native = req.connections.answers[0].native_connections[0]
    assert len(native.original.participants) == 3
    result = joining.propose_joining(req)
    assert result.proposals[0].native_memberships == (native,)
    assert len(result.proposals[0].pair_occurrence_ids) == 2
    assert len(result.proposals[0].native_memberships[0].original.participants) == 3
    assert not result.proposals[0].hypotheses


def test_reverse_and_duplicate_queries_share_one_pair_proposal(matched_bolt):
    req,sample = matched_bolt
    first = sample.request.queries[0]
    reverse = first.validated_replace(query_id="reverse",occurrence_a=first.occurrence_b,occurrence_b=first.occurrence_a)
    repeated = first.validated_replace(query_id="repeat")
    queried = connections.query_connections(sample.request.validated_replace(queries=(first,reverse,repeated)))
    result = joining.propose_joining(request_from(queried))
    assert len(result.proposals) == 1
    assert result.proposals[0].query_ids == (first.query_id,"reverse","repeat")
    assert result.proposals[0].original_answers == queried.answers


def test_repeated_hardware_keeps_physical_occurrence_identity(tmp_path):
    req,sample = prepared(tmp_path,shape=cq.Solid.makeCylinder(2,5),translations=((0.,0.,0.),(0.,0.,5.),(0.,0.,30.)),
        with_hardware=True,with_locations=True)
    ids = tuple(o.original.occurrence_id for o in sample.scene.result.occurrences)
    queries = tuple(connections.ConnectionQuery(query_id=f"pair-{i}",occurrence_a=ids[0],occurrence_b=ids[i],frame_id=sample.request.queries[0].frame_id) for i in (1,2))
    result = joining.propose_joining(request_from(connections.query_connections(sample.request.validated_replace(queries=queries))))
    hardware = {h.occurrence_id:h for p in result.proposals for h in p.hardware}
    assert set(hardware) == set(ids)
    assert len({h.definition_id for h in hardware.values()}) == 1
    assert all(h.allocation == "unresolved" for h in hardware.values())


def test_shared_third_hardware_remains_unallocated_across_pair_drafts(tmp_path):
    plate = cq.Workplane().box(20,20,4).faces(">Z").workplane().hole(6).val()
    shape = cq.Compound.makeCompound([plate,plate.translate((0.,0.,4.)),cq.Solid.makeCylinder(2.9,12,cq.Vector(0,0,-3))])
    req,sample = prepared(tmp_path,shape=shape,translations=((0.,0.,0.),)*3,with_hardware=True,with_locations=True)
    pin = next(row for row in sample.locations.result.locations.occurrences if any(c.category=="pin" for c in row.identification.candidates))
    plates = tuple(o.original.occurrence_id for o in sample.scene.result.occurrences if o.original.occurrence_id!=pin.occurrence_id)
    pairs = ((plates[0],plates[1]),(plates[0],pin.occurrence_id),(plates[1],pin.occurrence_id))
    queries = tuple(connections.ConnectionQuery(query_id=f"scope-{i}",occurrence_a=a,occurrence_b=b,frame_id=sample.request.queries[0].frame_id) for i,(a,b) in enumerate(pairs))
    result = joining.propose_joining(request_from(connections.query_connections(sample.request.validated_replace(queries=queries))))
    claim = next(c for c in result.hardware_claims if c.occurrence_id==pin.occurrence_id)
    assert claim.status == "shared_candidate_requires_allocation"
    assert len(claim.proposal_ids) == 3
    assert all(h.allocation == "unresolved" for p in result.proposals for h in p.hardware if h.occurrence_id==pin.occurrence_id)
    retained = [l for p in result.proposals for h in p.hardware if h.occurrence_id==pin.occurrence_id for l in h.locations]
    assert retained and all(l==pin for l in retained)
    assert all(l.contact_stack.ordered_member_ids is None and l.contact_stack.retained_part_ids is None for l in retained)


def test_parent_query_budget_keeps_unvisited_pair_not_evaluated(tmp_path):
    req,sample = prepared(tmp_path,snapshot=connection_samples.settings(budget=1),translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,20.)))
    ids = tuple(o.original.occurrence_id for o in sample.scene.result.occurrences)
    queries = (sample.request.queries[0],connections.ConnectionQuery(query_id="unvisited",occurrence_a=ids[1],occurrence_b=ids[2],frame_id=sample.request.queries[0].frame_id))
    queried = connections.query_connections(sample.request.validated_replace(queries=queries))
    result = joining.propose_joining(request_from(queried))
    pending = next(p for p in result.proposals if p.query_ids==("unvisited",))
    assert pending.status == "not_evaluated"
    assert not pending.hypotheses
    assert pending.original_answers[0].status == "budget_exhausted"


def test_proposal_does_not_import_cad_or_repeat_recognition(matched_bolt,monkeypatch):
    req,_ = matched_bolt
    def forbidden(*args,**kwargs):
        raise AssertionError("Joining proposals must consume owner evidence without new CAD recognition")
    for owner,names in ((interpreter,("interpret_cad","interpret_geometry")),(features,("build_part_features","reload_part_features")),
        (mating,("build_mating_analysis","reload_mating_analysis")),(identification,("identify_fasteners","reload_fastener_identification")),
        (locations,("locate_fasteners","reload_fastener_locations"))):
        for name in names:
            monkeypatch.setattr(owner,name,forbidden)
    monkeypatch.setattr(cq.Assembly,"load",forbidden)
    monkeypatch.setattr(cq.importers,"importStep",forbidden)
    assert "mechanical_fastening" in methods(joining.propose_joining(req))


@pytest.mark.parametrize("fault",["bom","context","settings"])
def test_stale_bom_context_or_effective_settings_are_rejected(contact,fault):
    req,_ = contact
    with pytest.raises(ValueError):
        if fault == "bom":
            req.validated_replace(bom=req.bom.validated_replace(source=req.bom.source.validated_replace(revision="stale")))
        elif fault == "context":
            req.validated_replace(context=req.context.validated_replace(request=connection_samples.scene_samples.matching_samples.ref("another-instruction")))
        else:
            req.validated_replace(settings=connection_samples.settings(budget=1))


def test_snapshot_and_owner_handoff_reject_invented_hypotheses(matched_bolt):
    req,_ = matched_bolt
    result = joining.propose_joining(req)
    assert joining.reload_joining(result.model_dump_json(),req) == result
    payload = joining.owner_payload(result,req)
    assert joining.JoiningResult.model_validate_json(payload.data_json) == result
    assert result.as_reference() in payload.evidence
    raw = result.model_dump(mode="json")
    raw["proposals"][0]["hypotheses"] = []
    with pytest.raises(ValueError):
        joining.reload_joining(json.dumps(raw),req)
    with pytest.raises(ValueError):
        joining.owner_payload(result,req.validated_replace(revision="new"))


def test_record_budget_rejects_without_truncating_source_evidence(matched_bolt):
    req,_ = matched_bolt
    with pytest.raises(ValueError):
        joining.propose_joining(req.validated_replace(max_records=1))


class CoordinatorCase:
    """Real optional proposal stage; unresolved engineering fields are delivered as drafts."""
    def __init__(self,tmp_path,modify_request=None,*,receive_joining=False):
        self.connection_case = connection_samples.CoordinatorCase(tmp_path)
        self.case = self.connection_case.case
        self.modify_request = modify_request
        self.calls = []
        self.joining_calls = []
        base = self.case
        previous_config = base.config
        targets = ("joining_proposals","joining") if receive_joining else ("joining_proposals",)
        base.config = base.config.validated_replace(stages=cad.stage_scope(*targets))
        refs = {r.record_id:r for r in base.request.evidence if r.record_id!=previous_config.record_id}
        refs[base.config.record_id] = base.config.as_reference()
        base.request = base.request.validated_replace(instruction=base.request.instruction.validated_replace(run_id="joining-"+uuid4().hex),evidence=tuple(refs.values()))
        base.context = plan._context(base.request,base.settings)
        base.scene_request = base.scene_request.validated_replace(context=base.context)
        base.bom_result = base.bom_result.validated_replace(context=base.context)
        owners = dict(base.coordinator.services.owners)
        owners["wi_proposals"] = joining.bind_joining_proposals(self.provide)
        if receive_joining:
            owners["wi_reviewed_joining"] = cad.CadOwnerBinding("explicit-test-receiver-1",self.receive)
        base.coordinator = cad.AssemblyPlanningCoordinator(base.config,cad.CadServices(owners))
        input_paths = tuple(str(tmp_path/("captured-"+sid+".source")) for sid in base.sources)
        base.store.create_run(RunManifest(run_id=base.request.instruction.run_id,invocation_id=uuid4().hex,created_at=datetime.now(timezone.utc),
            context=base.context,effective_settings=plan.record_reference(base.settings,"effective-settings",base.settings.schema_version),
            code_revision="joining-proposal-integration",schema_versions=(dict(component="cad",version=cad.VERSION),),runtime_versions=base.config.runtime_versions,
            input_paths=input_paths,requested_profile="diagnostic"))

    def provide(self,invocation):
        self.calls.append(invocation)
        call = invocation.call
        owner = next(d for d in call.dependencies if d.owner_id=="wi_interfaces")
        result = connections.ConnectionResult.model_validate_json(next(p.data_json for p in owner.payloads if p.owner_schema=="assembly-connection-query/1"))
        request = joining.JoiningRequest(record_id="coordinator-joining-proposals",revision="1",context=call.context,
            connections=result,bom=call.bom,settings=call.settings,engine=joining.engine_stamp())
        return self.modify_request(invocation,request) if self.modify_request else request

    def run(self):
        return self.case.run()

    def receive(self,invocation):
        """Contract-only receipt double; supplies no specification or model update."""
        self.joining_calls.append(invocation)
        call = invocation.call
        draft = next(d for d in call.dependencies if d.owner_id=="wi_proposals")
        payload = plan.OwnerPayload(record_id="test-receipt:"+call.record_id,revision="1",owner_schema="joining-receiver-test/1",
            data_json='{"scope":"Test-only receipt of unresolved drafts; no joining validation performed"}',evidence=(draft.as_reference(),))
        return cad.CadOwnerResponse(cad.CadOwnerResult(record_id="test-receiver:"+call.record_id,revision="1",stage_id=call.stage_id,
            owner_id=call.owner_id,call=call.as_reference(),context=call.context,outcome="succeeded",payloads=(payload,)))


def test_actual_optional_coordinator_stage_delivers_unconfirmed_payload_successfully(tmp_path):
    case = CoordinatorCase(tmp_path)
    response = case.run()
    report = connection_samples.coordinator_samples.report(response)
    assert response.result.outcome == "succeeded", report.findings
    source = next(s.result for s in report.stages if s.stage_id=="scene")
    connection_owner = next(s.result for s in report.stages if s.stage_id=="connections")
    proposal_owner = next(s.result for s in report.stages if s.stage_id=="joining_proposals")
    assert proposal_owner.outcome == "succeeded"
    result = joining.JoiningResult.model_validate_json(proposal_owner.payloads[0].data_json)
    original = connections.ConnectionResult.model_validate_json(connection_owner.payloads[0].data_json)
    assert result.request.connections == original
    assert result.proposals and all(p.status=="unresolved" for p in result.proposals)
    assert not proposal_owner.model_update and not source.scene.joints
    assert not response.result.recipe and not response.result.coverage
    assert [i.call.operation for i in case.calls] == ["prepare"]


def test_coordinator_rejects_stale_bom_provider_without_accepting_a_draft(tmp_path):
    def stale(invocation,request):
        return request.validated_replace(bom=request.bom.validated_replace(source=request.bom.source.validated_replace(revision="stale")))
    case = CoordinatorCase(tmp_path,modify_request=stale)
    response = case.run()
    report = connection_samples.coordinator_samples.report(response)
    assert response.result.outcome == "failed"
    assert next(s for s in report.stages if s.stage_id=="joining_proposals").result is None


def test_optional_unresolved_draft_reaches_existing_joining_receiver_dependency(tmp_path):
    case = CoordinatorCase(tmp_path,receive_joining=True)
    response = case.run()
    report = connection_samples.coordinator_samples.report(response)
    assert response.result.outcome == "succeeded", report.findings
    proposal_owner = next(s.result for s in report.stages if s.stage_id=="joining_proposals")
    assert proposal_owner.outcome == "succeeded"
    drafts = joining.JoiningResult.model_validate_json(proposal_owner.payloads[0].data_json)
    assert drafts.proposals and all(p.status=="unresolved" for p in drafts.proposals)
    assert len(case.joining_calls) == 1
    received = next(d for d in case.joining_calls[0].call.dependencies if d.owner_id=="wi_proposals")
    assert received == proposal_owner
    assert received.payloads == proposal_owner.payloads
    assert joining.JoiningResult.model_validate_json(received.payloads[0].data_json) == drafts
    receiver = next(s.result for s in report.stages if s.stage_id=="joining")
    assert receiver.model_update is None
    assert all(p.selected_method is None and not p.engineering_validated for p in drafts.proposals)

