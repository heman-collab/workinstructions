"""Independent joining scope/evidence checks, using actual STEP owner outputs."""
from dataclasses import replace

import pytest

import cad_part_catalog as catalog
import cad_interpretation_coverage as coverage
import test_wi_assembly_joining_proposals as samples
from work_instruction import assembly_scene_adapter as scene
from work_instruction.assembly_contracts import OccurrenceMapping


def replace_current_matching(sample, package):
    original = sample.scene.result.request
    refs = {r.record_id:r for r in original.context.dependencies}
    refs.update({r.record_id:r for r in package.result.request.context.dependencies})
    refs[package.result.record_id] = package.result.as_reference()
    sr = original.validated_replace(matching=package.result, context=original.context.validated_replace(dependencies=tuple(refs.values())))
    sp = scene.build_scene(sr, replace(sample.scene.runtime, matching=package))
    parents = tuple(p.result for p in (sample.mating, sample.identification, sample.locations) if p is not None)
    context = samples.connection_samples.context_for(sr.context, sample.request.settings, sp.result, *parents)
    return sample.request.validated_replace(scene=sp.result, context=context)


def catalogue_bom_case(tmp_path, *, current_row, catalogue_row):
    """Same current BOM bytes; catalogue and authoritative matcher may map differently."""
    specs = [dict(number="P1", name="Structural bracket", quantity=2., unit="each", basis="per_assembly"),
        dict(number="P2", name="Bolt M6", quantity=2., unit="each", basis="per_assembly")]
    _, initial = samples.prepared(tmp_path, specs=specs)
    runtime = initial.scene.runtime
    cp = runtime.catalog
    mp = runtime.matching
    matcher_samples = samples.connection_samples.scene_samples.matching_samples
    data = (mp.result.request, cp.structure, None, mp.bom_originals)
    data = matcher_samples.updates(data, identity_declarations=(matcher_samples.identity(data, value="P1" if current_row == 0 else "P2"),))
    mp = matcher_samples.build(data)
    bom = mp.result.request.bom
    ev = matcher_samples.ref("independent-catalogue-bom-mapping")
    mappings = tuple(OccurrenceMapping(mapping_id=f"old-catalogue-map-{i}", status="matched", occurrence_id=o.occurrence_id,
        bom_row_ids=(bom.rows[catalogue_row].row_id,), source_bindings=(o.source.source, bom.source), evidence_references=(ev,))
        for i, o in enumerate(cp.structure.result.structure.occurrences))
    be = catalog.BomEvidence(record_id="catalogue-bom", revision="1", sources=(bom.source,), rows=bom.rows, mappings=mappings)
    ctx = cp.result.request.current_context
    refs = {r.record_id:r for r in (*ctx.dependencies, ev, be.as_reference())}
    sources = {s.source_id:s for s in (*ctx.sources, bom.source)}
    cr = cp.result.request.validated_replace(bom=be, current_context=ctx.validated_replace(sources=tuple(sources.values()), dependencies=tuple(refs.values())))
    cp = catalog.build_part_catalog(cr, cp.structure, bom_originals=mp.bom_originals)
    cv = coverage.build_interpretation_coverage(initial.scene.result.request.coverage.request.validated_replace(catalogue=cp.result), coverage.CoverageRuntime((cp,)))
    refs = {r.record_id:r for r in initial.scene.result.request.context.dependencies}
    for context in (cp.result.request.current_context, mp.result.request.context):
        refs.update({r.record_id:r for r in context.dependencies})
    for parent in (cp.result, mp.result, cv.result):
        refs[parent.record_id] = parent.as_reference()
    sr = initial.scene.result.request.validated_replace(catalog=cp.result, matching=mp.result, coverage=cv.result,
        context=initial.scene.result.request.context.validated_replace(dependencies=tuple(refs.values())))
    sp = scene.build_scene(sr, scene.SceneRuntime(cp, mp))
    fp = samples.features.build_part_features(initial.features.result.request.validated_replace(catalog=cp.result), cp)
    mate = samples.mating.build_mating_analysis(initial.mating.result.request.validated_replace(features=fp.result), fp, initial.metadata)
    hr = samples.identification.FastenerRequest(record_id="review-identification", revision="1", features=fp.result,
        metadata=initial.metadata.result, owner_sha256=samples.identification.owner_stamp())
    hardware = samples.identification.identify_fasteners(hr, fp, initial.metadata)
    context = samples.connection_samples.context_for(sp.result.request.context, initial.request.settings, sp.result, mate.result, hardware.result)
    qr = initial.request.validated_replace(context=context, scene=sp.result, mating=mate.result, identification=hardware.result)
    return samples.request_from(samples.connections.query_connections(qr))


@pytest.mark.parametrize("same_association", [False, True])
def test_current_match_controls_catalogue_bom_evidence_even_with_original_text_confidence(tmp_path, same_association):
    request = catalogue_bom_case(tmp_path, current_row=1 if same_association else 0, catalogue_row=1)
    result = samples.joining.propose_joining(request)
    hardware = result.proposals[0].hardware
    assert hardware
    for item in hardware:
        assert item.identification.candidates[0].confidence == "text_hypothesis"
        original = next(e for e in item.identification.evidence if e.basis == "bom_description")
        assessed = next(r for r in item.role_evidence if r.original == original)
        assert assessed.disposition == ("usable_hypothesis" if same_association else "unresolved")
        assert ("bolt" in assessed.supported_categories) == same_association
        assert ("bolt" in item.eligible_categories) == same_association
        assert original.value == "Bolt M6"
    assert ("mechanical_fastening" in samples.methods(result)) == same_association


def test_inactive_occurrence_is_retained_without_supporting_active_method(tmp_path):
    request, _ = samples.prepared(tmp_path, states=("active", "suppressed"),
        specs=[dict(number="P1", name="Bolt M6", quantity=2., unit="each", basis="per_assembly")])
    result = samples.joining.propose_joining(request)
    suppressed = next(h for p in result.proposals for h in p.hardware if h.configuration_state == "suppressed")
    assert suppressed.bom_role.categories == ("bolt",)
    assert not suppressed.eligible_categories
    assert not result.proposals[0].hypotheses


def test_native_partial_group_does_not_become_pair_method_or_complete_joint(tmp_path):
    request, _ = samples.prepared(tmp_path, native=True, participant_kind="definition", mating_scope=())
    result = samples.joining.propose_joining(request)
    proposal = result.proposals[0]
    assert proposal.native_memberships
    assert all(m.relevance == "partially_resolved" for m in proposal.native_memberships)
    assert result.unassigned_native
    assert not proposal.hypotheses
    assert proposal.selected_method is None and not proposal.engineering_validated
    handoff = samples.joining.joining_handoff(result, request, "Joining specification validator")
    assert handoff.unassigned_native == result.unassigned_native


def test_native_declaration_outside_query_pair_survives_standalone_draft_handoff(tmp_path, monkeypatch):
    geometry_samples = samples.connection_samples.scene_samples.geometry_samples
    original = geometry_samples.prepared
    def native_geometry(path, **options):
        # Reuse the explicit native-declaration fixture without nesting its
        # three occurrences; its native definition participant remains unmapped.
        with monkeypatch.context() as local:
            local.setattr(geometry_samples, "prepared", original)
            _, fp, _ = samples.connection_samples.mating_samples.prepared(path,
                declarations=True, participant_kind="definition", **options)
        return fp.result.request, fp.catalog, None
    monkeypatch.setattr(geometry_samples, "prepared", native_geometry)
    _, sample = samples.prepared(tmp_path, translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,20.)))
    declaration = sample.mating.result.mating.declared_connections[0]
    known = {p.occurrence_id for p in declaration.participants if p.occurrence_id is not None}
    unmentioned = tuple(o.original.occurrence_id for o in sample.scene.result.occurrences if o.original.occurrence_id not in known)
    assert len(unmentioned) == 2
    query = sample.request.queries[0].validated_replace(occurrence_a=unmentioned[0], occurrence_b=unmentioned[1])
    request = samples.request_from(samples.connections.query_connections(sample.request.validated_replace(queries=(query,))))
    result = samples.joining.propose_joining(request)
    assert result.unassigned_native == (declaration,)
    assert all(not p.native_memberships for p in result.proposals)
    handoff = samples.joining.joining_handoff(result, request, "Joining specification validator")
    assert handoff.unassigned_native == result.unassigned_native


@pytest.mark.parametrize("both_relevant", [False, True])
def test_third_hardware_requires_existing_relevant_geometry_to_both_requested_members(tmp_path, both_relevant):
    cq = samples.cq
    first = cq.Workplane().box(20,20,4).faces(">Z").workplane().hole(6).val()
    second = cq.Workplane().box(20,20,4).faces(">Z").workplane().hole(6 if both_relevant else 6.6).val().translate((0.,0.,4.))
    pin = cq.Solid.makeCylinder(2.9,12,cq.Vector(0,0,-4))
    shape = cq.Compound.makeCompound([first, second, pin])
    _, sample = samples.prepared(tmp_path, shape=shape, translations=((0.,0.,0.),)*3, with_hardware=True, with_locations=True,
        specs=[dict(number="P1",name="Bolt M6",quantity=1.,unit="each",basis="per_assembly")])
    hardware = next(row for row in sample.locations.result.locations.occurrences if any(c.category=="pin" for c in row.identification.candidates))
    plates = tuple(o.original.occurrence_id for o in sample.scene.result.occurrences if o.original.occurrence_id!=hardware.occurrence_id)
    assert {c.occurrence_id for c in hardware.counterparts} == set(plates)
    matching_samples = samples.connection_samples.scene_samples.matching_samples
    mp = sample.scene.runtime.matching
    data = (mp.result.request, sample.scene.runtime.catalog.structure, None, mp.bom_originals)
    index = next(i for i,o in enumerate(data[0].structure.structure.occurrences) if o.occurrence_id==hardware.occurrence_id)
    updated = matching_samples.build(matching_samples.updates(data, identity_declarations=(matching_samples.identity(data,kind="occurrence",index=index),)))
    query_request = replace_current_matching(sample, updated)
    query = query_request.queries[0].validated_replace(occurrence_a=plates[0],occurrence_b=plates[1])
    request = samples.request_from(samples.connections.query_connections(query_request.validated_replace(queries=(query,))))
    result = samples.joining.propose_joining(request)
    proposed = next(h for h in result.proposals[0].hardware if h.occurrence_id==hardware.occurrence_id)
    assert "bolt" in proposed.eligible_categories
    hypotheses = [h for h in result.proposals[0].hypotheses if h.method=="mechanical_fastening"]
    assert bool(hypotheses) == both_relevant
    for hypothesis in hypotheses:
        assert set(hypothesis.occurrence_ids) == {*plates,hardware.occurrence_id}
        assert hypothesis.hardware_occurrence_ids == (hardware.occurrence_id,)
        assert proposed.allocation == "unresolved"


@pytest.fixture(scope="module")
def handoff_draft(tmp_path_factory):
    request, _ = samples.prepared(tmp_path_factory.mktemp("joining-review-handoff"),
        specs=[dict(number="P1", name="Bolt M6", quantity=2., unit="each", basis="per_assembly")])
    result = samples.joining.propose_joining(request)
    return request, result


@pytest.mark.parametrize("consumer", samples.joining.Consumer.__args__)
def test_future_owner_handoff_keeps_draft_scope_without_engineering_approval(handoff_draft, consumer):
    request, result = handoff_draft
    handoff = samples.joining.joining_handoff(result, request, consumer)
    assert handoff.proposals == result.proposals
    assert handoff.hardware_claims == result.hardware_claims
    assert handoff.coverage == result.coverage
    assert handoff.context == request.context
    assert handoff.connections == request.connections.as_reference()
    assert all(p.selected_method is None and not p.engineering_validated for p in handoff.proposals)
