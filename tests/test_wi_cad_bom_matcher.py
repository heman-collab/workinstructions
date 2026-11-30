"""Source-bound matching tests; native reader and prepared parser reports are fixtures."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest
import cad_bom_matcher as upstream
import cad_metadata_pmi as metadata
import cad_assembly_structure as structure
from work_instruction import cad_bom_matcher as matching
from work_instruction import plan, assembly_requirements as requirements
from work_instruction.assembly_contracts import ContractContext, SourceRecord, Quantity
import test_wi_cad_part_catalog as samples
import test_wi_cad_metadata_pmi as metadata_samples
import test_wi_cad_format_adapters as native


def ref(name): return native.source_samples.ref(name)


def prepared_bom(specs=None,*,artifact_revision="B"):
    specs=specs if specs is not None else [dict(number="P1",quantity=2.,unit="each",basis="per_assembly")]
    content=json.dumps(specs,sort_keys=True).encode()
    source=SourceRecord(source_id="bom",revision=artifact_revision,kind="bom",declared_format="json",location="synthetic-source.json",availability="available",content_sha256=sha256(content).hexdigest())
    rows=[];bases=[]
    for i,spec in enumerate(specs):
        locator=f"rows:{i}"
        raw={"component id":spec.get('component_id',f"generated-{i}")}
        if spec.get('number') is not None: raw['part number']=spec['number']
        if spec.get('revision') is not None: raw['product revision']=spec['revision']
        fields={'description':spec.get('name','BOM component')}
        if 'material' in spec: fields['material']=spec['material'];raw['material']=spec['material']
        row=dict(component_id=raw['component id'],parent_id=spec.get('parent',''),fields=fields,raw_fields=raw,evidence_reference=f"sha256:{source.content_sha256}:{locator}",measurements={'normalized':{'quantity':{'value':spec.get('quantity'), 'unit':spec.get('unit')}}})
        rows.append(row)
        bases.append(plan.QuantityBasis(source_row_id=locator,basis=spec.get('basis','unresolved'),evidence=ref(f"quantity-basis-{i}"),explanation="Explicit source quantity basis fixture"))
    bom=plan.adapt_prepared_bom(dict(source_sha256=source.content_sha256,rows=rows),source,tuple(bases))
    return bom,{'bom':content}


def context(sr,mp,bom,records=()):
    sources={s.source_id:s for s in sr.request.adapter.request.intake.request.context.sources};sources[bom.source.source_id]=bom.source
    refs={r.record_id:r for r in (sr.as_reference(),matching.bom_reference(bom),*(b.evidence for b in bom.bases))}
    if mp: refs[mp.result.record_id]=mp.result.as_reference()
    for record in records:
        value=record.observation if isinstance(record,matching.ScopedObservation) else record
        refs[value.record_id]=value.as_reference()
        for r in getattr(value,'evidence',()): refs[r.record_id]=r
        for source in getattr(value,'sources',()): sources[source.binding.source_id]=source.binding;refs[source.record.record_id]=source.record
        if getattr(value,'verification_report',None): refs[value.verification_report.record_id]=value.verification_report
    return ContractContext(assembly_id='assembly',assembly_revision='A',request=ref('wi-request'),sources=tuple(sources.values()),settings=(),dependencies=tuple(refs.values()))


def prepared(specs=None,*,reader=None,with_metadata=False,artifact_revision='B'):
    _,sp,mp=samples.prepared(reader or native.semantics,with_metadata=with_metadata)
    bom,originals=prepared_bom(specs,artifact_revision=artifact_revision)
    req=matching.MatchingRequest(record_id='matching',revision='1',structure=sp.result,metadata=mp.result if mp else None,bom=bom,
        context=context(sp.result,mp,bom),engine=matching.engine_stamp())
    return req,sp,mp,originals


def updates(data,**kwargs):
    req,sp,mp,originals=data
    values={**{field:getattr(req,field) for field in type(req).model_fields},**kwargs}
    records=(*values['identity_declarations'],*values['associations'],*values['quantity_scopes'],*values['observations'])
    values['context']=context(values['structure'],mp,values['bom'],records)
    return matching.MatchingRequest.model_validate(values),sp,mp,originals


def identity(data,*,kind='definition',index=0,field='part_number',value='P1',name=None):
    req=data[0]
    target=req.structure.structure.definitions[index].definition_id if kind=='definition' else req.structure.structure.occurrences[index].occurrence_id if kind=='occurrence' else req.bom.rows[index].row_id
    return matching.IdentityDeclaration(record_id=name or f"identity-{kind}-{index}-{field}-{value}",revision='1',subject=matching.Subject(kind=kind,target_id=target),field=field,value=value,evidence=(ref('identity-source-meaning'),),statement='Explicit product identity meaning, not a display-name inference')


def association(data,*,kind='definition',index=0,row=0,name=None):
    target=data[0].structure.structure.definitions[index].definition_id if kind=='definition' else data[0].structure.structure.occurrences[index].occurrence_id
    return matching.ExplicitAssociation(record_id=name or f"associate-{kind}-{index}-{row}",revision='1',scope='instance' if kind=='occurrence' else 'definition',cad_id=target,bom_row_id=data[0].bom.rows[row].row_id,evidence=(ref('explicit-source-association'),),statement='Explicitly declared source association')


def quantity_scopes(data):
    req=data[0];population=req.occurrence_ids if req.occurrence_ids is not None else tuple(o.occurrence_id for o in req.structure.structure.occurrences)
    return tuple(matching.QuantityScope(record_id=f'quantity-scope-{i}',revision='1',bom_row_id=r.row_id,occurrence_ids=population,source_basis=r.quantity.basis,evidence=(ref('declared-cad-count-population'),),statement='Quantity declared total for these retained source occurrences only') for i,r in enumerate(req.bom.rows))


def build(data): return matching.build_matching(*data)


def identified(data,*,quantity=True):
    return updates(data,identity_declarations=(identity(data),),quantity_scopes=quantity_scopes(data) if quantity else ())


def test_repeated_occurrences_match_once_and_do_not_sum_definitions(monkeypatch):
    data=identified(prepared())
    calls=[];original=upstream.match_cad_bom
    def observe(*args,**kwargs): calls.append(kwargs);return original(*args,**kwargs)
    monkeypatch.setattr(upstream,'match_cad_bom',observe)
    result=build(data).result
    assert calls and len(calls[0]['cad']['instances'])==2 and len(calls[0]['cad']['parts'])==1
    assert len(result.matching.occurrences)==2 and all(m.status=='matched' for m in result.matching.occurrences)
    q=result.matching.quantities[0]
    assert q.known_matched_instances==q.expected_instances==2 and q.status=='balanced_in_declared_scope'
    assert result.matching.coverage.source_inventory.suppressed_occurrences==1
    assert result.matching.coverage.assembly_completeness=='not_established'
    assert len({m.occurrence_id for m in result.matching.mappings if m.occurrence_id})==2


def test_generic_component_id_and_display_name_are_not_product_numbers():
    data=prepared([dict(component_id='P1',quantity=2.,unit='each',basis='per_assembly',name='Same display name')])
    result=build(identified(data)).result
    bom_identity=next(i for i in result.matching.identities if i.subject.kind=='bom_row')
    assert bom_identity.part_number is None
    assert result.matching.coverage.bom_rows_without_product_number==(data[0].bom.rows[0].row_id,)
    assert all(m.status!='matched' for m in result.matching.occurrences)


def test_name_only_candidates_require_explicit_mapping():
    data=prepared([dict(number='P1',quantity=2.,unit='each',basis='per_assembly',name='Same display name')])
    result=build(data).result
    assert all(m.status=='ambiguous' and m.basis=='name_suggestion' for m in result.matching.occurrences)
    linked=build(updates(data,associations=(association(data),))).result
    assert all(m.status=='matched' and m.part_number_comparison=='unverified' for m in linked.matching.occurrences)


def test_explicit_mapping_unknown_bom_number_preserves_known_cad_number():
    data=prepared([dict(component_id='generated-row',quantity=2.,unit='each',basis='per_assembly')])
    result=build(updates(identified(data),associations=(association(data),))).result
    assert all(m.status=='matched' and m.part_number_comparison=='unverified' and m.basis=='explicit_source_association_unknown_bom_product_number' for m in result.matching.occurrences)
    assert next(i for i in result.matching.identities if i.subject.kind=='definition').part_number=='P1'
    assert json.loads(result.matching.upstream_input_json)['bom_rows']==[]
    assert result.matching.quantities[0].status=='balanced_in_declared_scope'


def test_instance_and_definition_mapping_conflicts_keep_implicated_rows():
    data=prepared([dict(number='P1',quantity=1.,unit='each',basis='per_assembly'),dict(number='P1',quantity=1.,unit='each',basis='per_assembly')])
    data=updates(data,associations=(association(data,row=0),association(data,kind='occurrence',row=1)))
    result=build(data).result
    conflict=next(m for m in result.matching.occurrences if m.status=='conflict')
    assert set(conflict.declared_row_ids)=={r.row_id for r in data[0].bom.rows}
    canonical=next(m for m in result.matching.mappings if m.occurrence_id==conflict.occurrence_id)
    assert canonical.status=='conflicting' and len(canonical.bom_row_ids)==2


def test_competing_same_target_mappings_preserved_instead_of_upstream_duplicate_error():
    data=prepared([dict(number='P1'),dict(number='P2')])
    result=build(updates(data,associations=(association(data,row=0),association(data,row=1)))).result
    assert all(m.status=='conflict' and len(m.declared_row_ids)==2 for m in result.matching.occurrences)


def test_multiple_rows_same_product_are_ambiguous_until_explicit_selection():
    data=identified(prepared([dict(number='P1'),dict(number='P1')]),quantity=False)
    result=build(data).result
    assert all(m.status=='ambiguous' and len(m.candidate_row_ids)==2 for m in result.matching.occurrences)
    result=build(updates(data,associations=(association(data,row=1),))).result
    assert all(m.bom_row_id==data[0].bom.rows[1].row_id for m in result.matching.occurrences)


def test_artifact_revision_labels_do_not_become_product_revision_conflicts():
    result=build(identified(prepared(artifact_revision='completely-different-artifact-revision'))).result
    assert all(m.status=='matched' and m.product_revision_comparison=='unverified' for m in result.matching.occurrences)


def test_known_product_revision_conflict_rejects_explicit_association():
    data=prepared([dict(number='P1',revision='B')])
    result=build(updates(data,identity_declarations=(identity(data),identity(data,field='product_revision',value='A')),associations=(association(data),))).result
    assert all(m.status=='conflict' and m.product_revision_comparison=='conflicting' for m in result.matching.occurrences)
    assert all(m.bom_row_ids for m in result.matching.mappings if m.occurrence_id)


def test_known_cad_identity_conflict_is_not_overridden_by_explicit_unknown_number_row():
    data=prepared([dict(quantity=2.,unit='each',basis='per_assembly')])
    result=build(updates(data,identity_declarations=(identity(data),identity(data,kind='occurrence',value='P2')),associations=(association(data),))).result
    assert result.matching.occurrences[0].status=='conflict'
    assert result.matching.occurrences[1].status=='matched'


def test_conflicting_bom_product_claims_do_not_silently_disappear_from_candidates():
    data=prepared([dict(number='P1')])
    result=build(updates(data,identity_declarations=(identity(data),identity(data,kind='bom_row',value='P2')))).result
    assert all(m.status=='conflict' and m.candidate_row_ids==(data[0].bom.rows[0].row_id,) for m in result.matching.occurrences)


@pytest.mark.parametrize('value,unit,basis,parent,expected',[(2.,'each','per_assembly','',True),(2.,'piece','run_total','',True),(0.,'each','per_assembly','',False),(.5,'each','per_assembly','',False),(2.,'kg','per_assembly','',False),(2.,'each','per_parent','parent',False),(None,None,'unresolved','',False)])
def test_quantity_scope_is_explicit_and_unsupported_inputs_not_rounded(value,unit,basis,parent,expected):
    data=identified(prepared([dict(number='P1',quantity=value,unit=unit,basis=basis,parent=parent)]))
    q=build(data).result.matching.quantities[0]
    assert (q.status=='balanced_in_declared_scope')==expected
    assert q.original_quantity==data[0].bom.rows[0].quantity
    if not expected: assert q.status=='unresolved' and q.difference is None


def test_known_count_without_population_declaration_remains_unresolved():
    q=build(identified(prepared(),quantity=False)).result.matching.quantities[0]
    assert q.expected_instances==2 and q.known_matched_instances==2 and q.status=='unresolved'


def test_subset_quantity_scope_does_not_claim_whole_source_balance():
    data=prepared([dict(number='P1',quantity=1.,unit='each',basis='per_assembly')])
    first=data[0].structure.structure.occurrences[0].occurrence_id
    data=updates(data,occurrence_ids=(first,))
    result=build(identified(data)).result
    assert result.matching.quantities[0].status=='balanced_in_declared_scope'
    assert result.matching.coverage.outside_scope_occurrence_ids
    assert result.matching.coverage.assembly_completeness=='not_established'


def test_quantity_mismatch_and_ambiguous_count_remain_different():
    result=build(identified(prepared([dict(number='P1',quantity=3.,unit='each',basis='per_assembly')]))).result
    q=result.matching.quantities[0]
    assert q.status=='mismatch_in_declared_scope' and q.difference==-1
    data=prepared([dict(number='P1',quantity=2.,unit='each',basis='per_assembly'),dict(number='P1',quantity=2.,unit='each',basis='per_assembly')])
    result=build(identified(data)).result
    assert all(q.status=='unresolved' and q.unresolved_occurrence_ids for q in result.matching.quantities)


def test_source_material_conflicts_do_not_erase_identity_or_counts():
    data=identified(prepared([dict(number='P1',quantity=2.,unit='each',basis='per_assembly',material='Steel')],with_metadata=True))
    result=build(data).result
    assert all(m.status=='matched' for m in result.matching.occurrences)
    assert result.matching.quantities[0].known_matched_instances==2
    assert len(result.matching.property_comparisons)==2
    assert all(c.status=='conflict' and c.authority=='occurrence_row_comparison_only_not_definition_wide_requirements' for c in result.matching.property_comparisons)
    assert all(c.reconciliation.requirements[0].conflicting_observation_pairs for c in result.matching.property_comparisons)


def observed(data,kind,index,property,value,unit,quantity_kind,*,name):
    target=data[0].bom.rows[index].row_id if kind=='bom_row' else data[0].structure.structure.occurrences[index].occurrence_id if kind=='occurrence' else data[0].structure.structure.definitions[index].definition_id
    subject=matching.Subject(kind=kind,target_id=target)
    source=matching._subject_source(data[0],subject)
    obs=requirements.RequirementObservation(record_id=name,revision='1',owner_id=target,property=property,quantity_kind=quantity_kind,value=value,unit=unit,status='declared',purpose='physical_value',basis='Explicit subject-bound observation',sources=(requirements.RequirementSource(record=ref(name+'-source'),binding=source,kind='bom' if kind=='bom_row' else 'cad',locator=name),))
    return matching.ScopedObservation(subject=subject,observation=obs,bom_scope='per_associated_occurrence' if kind=='bom_row' else 'unresolved')


def test_occurrence_specific_equivalent_unit_comparison_does_not_spread_to_sibling():
    data=identified(prepared())
    obs=(observed(data,'occurrence',0,'length',100.,'mm','length',name='cad-length'),observed(data,'bom_row',0,'length',.1,'m','length',name='bom-length'))
    result=build(updates(data,observations=obs)).result
    assert len(result.matching.property_comparisons)==1
    c=result.matching.property_comparisons[0]
    assert c.status=='resolved' and c.occurrence_id==data[0].structure.structure.occurrences[0].occurrence_id
    assert c.originals==obs and c.reconciliation.request.part_id==c.definition_id
    assert all(o.original.owner_id==c.definition_id for o in c.reconciliation.requirements[0].observations)
    assert all(original.observation.owner_id!=c.definition_id for original in c.originals)


def test_unsupported_property_kind_is_retained_unresolved():
    data=identified(prepared())
    obs=(observed(data,'definition',0,'torque',20.,'N*m','torque',name='cad-torque'),observed(data,'bom_row',0,'torque',20.,'N*m','torque',name='bom-torque'))
    result=build(updates(data,observations=obs)).result
    assert all(c.status=='unresolved' for c in result.matching.property_comparisons)
    assert result.matching.property_observations==obs


def test_changed_bom_bytes_and_prepared_rows_are_rejected():
    data=identified(prepared())
    with pytest.raises(ValueError,match='byte inventory/hash'):
        build((*data[:3],{'bom':b'changed'}))
    req=data[0];row=req.bom.rows[0]
    tampered=req.bom.validated_replace(rows=(row.validated_replace(description='changed without changing parser evidence'),))
    with pytest.raises(ValueError,match='Prepared BOM'):
        updates(data,bom=tampered)


def test_stale_snapshot_and_forged_mapping_are_rejected():
    data=identified(prepared());package=build(data)
    assert matching.reload_matching(package.result.model_dump_json(),*data).result.as_reference()==package.result.as_reference()
    altered=updates(data,occurrence_ids=(),quantity_scopes=())
    with pytest.raises(ValueError):
        matching.reload_matching(package.result.model_dump_json(),*altered)
    payload=package.result.model_dump(mode='json');payload['matching']['occurrences'][0]['part_number_comparison']='unverified'
    with pytest.raises(ValueError,match='snapshot differs'):
        matching.MatchingResult.model_validate(payload)


def test_scene_handoff_and_owner_payload_preserve_scoped_conflicts():
    data=identified(prepared([dict(number='P1',material='Steel')],with_metadata=True));package=build(data)
    handoff=matching.scene_matching_handoff(package,data[0]);payload=matching.owner_payload(package,data[0])
    assert handoff.matching_result==package.result.as_reference()
    assert handoff.matching.property_comparisons and handoff.matching.property_comparisons[0].status=='conflict'
    assert json.loads(payload.data_json)==handoff.model_dump(mode='json')
    assert payload.evidence[0]==package.result.as_reference()


def test_missing_definition_preserves_occurrence_and_explicit_association():
    def reader(call):
        report=native.semantics(call)
        first=report.instances[0].validated_replace(definition=None,issues=('Explicit unresolved definition fixture',))
        return report.validated_replace(instances=(first,*report.instances[1:]),fields=tuple(f.validated_replace(status='partial') if f.field=='assembly_tree' else f for f in report.fields))
    data=prepared(reader=reader)
    unresolved_id=next(o.occurrence_id for o in data[0].structure.structure.occurrences if o.definition_id is None)
    data=updates(identified(data),associations=(association(data,kind='occurrence').validated_replace(cad_id=unresolved_id),))
    result=build(data).result
    unresolved=next(m for m in result.matching.occurrences if m.definition_id is None)
    assert unresolved.status=='not_assessed' and unresolved.declared_row_ids==(data[0].bom.rows[0].row_id,)
    assert result.matching.coverage.known_occurrences==2 and result.matching.coverage.missing_definition_occurrence_ids
    assert result.matching.quantities[0].status=='unresolved'


def test_unused_definitions_and_unknown_configuration_are_retained():
    def reader(call):
        report=native.semantics(call)
        extra=report.entities[0].validated_replace(entity_id='unused-definition')
        second=report.instances[1].validated_replace(configuration_state='unresolved',issues=('Explicit unknown configuration fixture',))
        return report.validated_replace(entities=(*report.entities,extra),instances=(report.instances[0],second),fields=tuple(f.validated_replace(status='partial') if f.field=='assembly_tree' else f for f in report.fields))
    result=build(identified(prepared(reader=reader))).result
    assert len(result.matching.coverage.unused_definition_ids)==1
    assert result.matching.coverage.source_inventory.unresolved_configuration_occurrences==1
    assert any(m.configuration_state=='unresolved' for m in result.matching.occurrences)


def test_actual_cad_bytes_are_rechecked_at_matching_handoff():
    data=identified(prepared());package=build(data)
    source=data[1].source
    bad_source=replace(source,originals={k:v+b'changed' for k,v in source.originals.items()})
    bad=replace(package,structure=replace(package.structure,source=bad_source))
    with pytest.raises(ValueError): matching.scene_matching_handoff(bad,data[0])


def test_quantity_declaration_cannot_bind_a_different_population_or_basis():
    data=prepared();scope=quantity_scopes(data)[0]
    with pytest.raises(ValueError,match='exact requested CAD population'):
        updates(data,quantity_scopes=(scope.validated_replace(occurrence_ids=()),))
    with pytest.raises(ValueError,match='original BOM basis'):
        updates(data,quantity_scopes=(scope.validated_replace(source_basis='run_total'),))


def test_output_record_budget_fails_without_truncated_complete_claim():
    data=identified(prepared())
    with pytest.raises(ValueError,match='record limit'):
        build(updates(data,max_records=2))


def test_real_csv_parser_product_field_and_units_are_consumed_without_reparsing(tmp_path,monkeypatch):
    from backend.app.services import bom_parser
    monkeypatch.setattr(bom_parser,'configured_model',lambda:None)
    path=tmp_path/'bom.csv';path.write_text('part number,description,material,quantity (pcs)\nP1,Bracket,Steel,2\n',encoding='utf-8')
    parsed=bom_parser.parse_bom(path)
    source=SourceRecord(source_id='bom',revision='real-csv-revision',kind='bom',declared_format='csv',location=str(path),availability='available',content_sha256=sha256(path.read_bytes()).hexdigest())
    basis=plan.QuantityBasis(source_row_id='row:2',basis='per_assembly',evidence=ref('real-csv-basis'),explanation='Fixture declares total retained CAD population')
    bom=plan.adapt_prepared_bom(parsed,source,(basis,))
    data=prepared(with_metadata=True)
    req=matching.MatchingRequest(record_id='real-csv-match',revision='1',structure=data[1].result,metadata=data[2].result,bom=bom,context=context(data[1].result,data[2],bom),engine=matching.engine_stamp())
    current=(req,data[1],data[2],{'bom':path.read_bytes()})
    # The boundary consumes the supplied parser artifact; it must not parse the source again.
    monkeypatch.setattr(bom_parser,'parse_bom',lambda *a,**k: (_ for _ in ()).throw(AssertionError('Unexpected parser execution')))
    result=build(identified(current)).result
    assert all(m.status=='matched' for m in result.matching.occurrences)
    assert result.matching.quantities[0].status=='balanced_in_declared_scope'
    assert all(c.status=='conflict' for c in result.matching.property_comparisons)


def test_competing_cad_identity_cannot_make_incomplete_count_look_balanced():
    data=prepared([dict(number='P1',quantity=1.,unit='each',basis='per_assembly')])
    data=updates(data,identity_declarations=(identity(data),identity(data,kind='occurrence',value='P2')),quantity_scopes=quantity_scopes(data))
    result=build(data).result
    conflict=next(m for m in result.matching.occurrences if m.status=='conflict')
    assert conflict.candidate_row_ids==(data[0].bom.rows[0].row_id,)
    q=result.matching.quantities[0]
    assert q.expected_instances==q.known_matched_instances==1
    assert q.status=='unresolved' and q.unresolved_occurrence_ids==(conflict.occurrence_id,) and q.difference is None


def test_unknown_bom_product_number_without_mapping_is_not_definite_quantity_mismatch():
    result=build(identified(prepared([dict(quantity=2.,unit='each',basis='per_assembly')]))).result
    q=result.matching.quantities[0]
    assert q.expected_instances==2 and q.known_matched_instances==0 and q.status=='unresolved'


@pytest.mark.parametrize('source_number,cad_number,expected',[(12345,'P1','conflict'),(12345,'12345','matched'),(3.5,'3.5','matched')])
def test_numeric_exact_source_product_number_is_not_discarded(source_number,cad_number,expected):
    data=prepared([dict(number=source_number)])
    result=build(updates(data,identity_declarations=(identity(data,value=cad_number),),associations=(association(data),))).result
    row=next(i for i in result.matching.identities if i.subject.kind=='bom_row')
    assert row.part_number==str(source_number)
    assert all(m.status==expected for m in result.matching.occurrences)
    assert all(m.basis!='explicit_source_association_unknown_bom_product_number' for m in result.matching.occurrences)


def test_numeric_product_revision_retains_known_contradiction():
    data=prepared([dict(number='P1',revision=2)])
    result=build(updates(data,identity_declarations=(identity(data),identity(data,field='product_revision',value='1')),associations=(association(data),))).result
    assert all(m.status=='conflict' and m.product_revision_comparison=='conflicting' for m in result.matching.occurrences)


@pytest.mark.parametrize('property,conflicted',[('tolerance',False),('material',True)])
def test_inherited_metadata_discrepancies_affect_only_compared_exact_properties(property,conflicted):
    data=prepared([dict(number='P1',material='Aluminium 6061')],with_metadata=True)
    mr=data[2].result.request
    prop=next(f.original for f in data[2].result.metadata.facts if f.category==property)
    br=matching.bom_reference(data[0].bom)
    other=requirements.RequirementObservation(record_id='other-property',revision='1',owner_id=data[0].bom.rows[0].row_id,property=property,
        value=.2 if property=='tolerance' else 'Steel',unit='mm' if property=='tolerance' else None,quantity_kind='length' if property=='tolerance' else 'text',
        status='declared',purpose='manufacturing_tolerance' if property=='tolerance' else 'physical_value',basis='Supplied discrepancy fixture',
        sources=(requirements.RequirementSource(record=br,binding=data[0].bom.source,kind='bom',locator='fixture-property'),))
    evidence=ref('property-discrepancy-association')
    discrepancy=metadata.SuppliedDiscrepancy(discrepancy_id='property-discrepancy',subject=prop.subject,cad_properties=(prop,),other_observations=(other,),association_evidence=(evidence,),detail='Explicit unreconciled source discrepancy')
    mr=mr.validated_replace(discrepancies=(discrepancy,),current_context=metadata_samples.evidence_context(mr,evidence,observations=(other,)))
    mp=metadata.build_cad_metadata(mr,data[2].source)
    data=updates((data[0],data[1],mp,data[3]),metadata=mp.result)
    result=build(identified(data,quantity=False)).result
    assert result.matching.metadata_discrepancies==(discrepancy,)
    assert len(result.matching.property_comparisons)==2
    for comparison in result.matching.property_comparisons:
        assert {o.observation.property for o in comparison.originals}=={'material'}
        assert comparison.reconciliation.requirements[0].status=='resolved'
        assert (comparison.status=='conflict')==conflicted
        assert bool(comparison.inherited_discrepancies)==conflicted


@pytest.mark.parametrize('scope',['row_total','unresolved','per_associated_occurrence'])
def test_bom_mass_needs_per_occurrence_meaning_and_totals_are_not_divided(scope):
    data=identified(prepared())
    cad=observed(data,'definition',0,'mass',10.,'kg','mass',name='cad-mass')
    bom=observed(data,'bom_row',0,'mass',10.,'kg','mass',name='bom-mass').validated_replace(bom_scope=scope)
    package=build(updates(data,observations=(cad,bom)))
    result=package.result
    if scope=='per_associated_occurrence':
        assert len(result.matching.property_comparisons)==2 and all(c.status=='resolved' for c in result.matching.property_comparisons)
    else:
        assert not result.matching.property_comparisons
        gap=next(g for g in result.matching.unassessed_properties if g.subject.kind=='bom_row')
        assert ('row total' in gap.reason)==(scope=='row_total')
        assert next(o for o in result.matching.property_observations if o.subject.kind=='bom_row').observation.value==10.
        handoff=matching.scene_matching_handoff(package,result.request)
        assert handoff.matching.unassessed_properties==result.matching.unassessed_properties
        assert handoff.matching.property_observations==result.matching.property_observations


def test_exported_schemas_and_unavailable_structure_example_are_current():
    import cad_format_adapters as adapters
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/WORK_INSTRUCTION_CAD_BOM_MATCHER_INDEX.json').read_text())
    for entry in index['schemas']:
        assert json.loads((root/entry['path']).read_text())==getattr(matching,entry['class_name']).model_json_schema()
    example=index['examples'][0]
    req=matching.MatchingRequest.model_validate_json((root/example['path']).read_text())
    assert req.engine.code==matching.engine_stamp().code
    # A different installed Pint runtime needs a new explicit engine binding.
    req=req.validated_replace(engine=matching.engine_stamp())
    ar=req.structure.request.adapter
    source=adapters.reload_adapted_package(ar.model_dump_json(),ar.request,{'model':(root/example['cad_original']).read_bytes()},{})
    sp=structure.reload_assembly_structure(req.structure.model_dump_json(),req.structure.request,source)
    package=matching.build_matching(req,sp,None,{req.bom.source.source_id:(root/example['bom_original']).read_bytes()})
    assert not package.result.matching.occurrences
    assert package.result.matching.quantities[0].status=='unresolved'
    assert package.result.matching.coverage.assembly_completeness=='not_established'
    payload=matching.owner_payload(package,req)
    assert matching.SceneMatchingHandoff.model_validate_json(payload.data_json).matching==package.result.matching
