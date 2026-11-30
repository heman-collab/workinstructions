"""Real STEP source provider for the frozen CAD intake/structure/catalog owners.

Only facts actually retained by the STEP interpreter are published. Native Creo
constraints, material assignments and feature history remain unsupported.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re

import cad_intake_validation as intake
import cad_format_adapters as formats
import cad_assembly_structure as structure
import cad_metadata_pmi as metadata
import cad_part_catalog as catalog
import cad_feature_recognition as features
import cad_interpretation_coverage as coverage
from .assembly_contracts import (ArtifactReference, ContractContext, RecordReference,
    RigidPose, SourceBinding, SourceRecord, VersionedRecord)


def stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def identity(parent, child):
    return RigidPose(parent_frame_id=parent,child_frame_id=child,
        matrix=(1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.))


@dataclass(frozen=True)
class StepPreparation:
    context: ContractContext
    source: SourceRecord
    interpretation: dict
    intake: object
    adapted: object
    structured: object
    metadata: object
    catalog: object
    features: object
    coverage: object
    placements: tuple


def prepare_step(path, *, interpretation=None, request=None, settings=(), progress=None):
    import cadquery
    progress=progress or (lambda owner, result:None)
    from universal_cad_interpreter import interpret_cad
    path=Path(path).resolve()
    data=path.read_bytes();digest=sha256(data).hexdigest()
    if not data.lstrip().startswith(b'ISO-10303-21;'):
        raise ValueError('The source is not a STEP Part 21 file. Export native CAD to STEP first.')
    header=re.search(rb'FILE_SCHEMA\s*\(\s*\((.*?)\)\s*\)',data[:65536],re.S|re.I)
    if not header:raise ValueError('STEP FILE_SCHEMA is missing; format support is not inferred from the extension.')
    version=header.group(1).decode('ascii',errors='strict').strip().strip("'")
    actual=interpret_cad(path) if interpretation is None else interpretation
    if actual['source']['sha256']!=digest:
        raise ValueError('Interpreter report does not describe the captured STEP bytes.')
    source=SourceRecord(source_id='cad',revision=digest,kind='cad',declared_format='STEP Part 21',
        location=str(path),availability='available',content_sha256=digest)
    binding=SourceBinding(source_id='cad',revision=digest,content_sha256=digest)
    runtime_evidence=VersionedRecord(record_id='cadquery-step-provider',revision=stamp()+':'+cadquery.__version__)
    request=request or VersionedRecord(record_id='step-import:'+digest,revision='1').as_reference()
    context=ContractContext(assembly_id=path.stem,assembly_revision=digest,request=request,
        settings=settings,sources=(binding,),dependencies=(runtime_evidence.as_reference(),))
    supported={'geometry','source_ids','assembly_tree','transforms'}
    spec=formats.AdapterSpecification(record_id='cadquery-step',revision=stamp(),family='neutral',
        reader=intake.ReaderCapability(reader=runtime_evidence.as_reference(),formats=('step_part21',),
            versions=(version,),checks=('units',),geometry_basis='original',
            verification_basis='Actual CadQuery STEP load; source hash and revision-local occurrence inventory.'),
        runtime_version=cadquery.__version__,verification=runtime_evidence.as_reference(),license_required=False,
        fields=tuple(formats.FieldCapability(field=f,supported=f in supported,
            scope='STEP imported geometry/physical occurrences only; not native CAD design semantics') for f in formats.FIELDS))
    state=formats.RuntimeState(record_id='cadquery-step-runtime',revision=cadquery.__version__,adapter=spec.as_reference(),
        runtime_version=cadquery.__version__,available=True,license_status='not_required',macros_disabled=True,
        evidence=runtime_evidence.as_reference(),detail='In-process STEP reader. No native application, macro or network execution.')
    registry=formats.AdapterRegistry(record_id='step-registry',revision=stamp(),adapters=(spec,))
    source_request=intake.IntakeRequest(record_id='step-intake',revision=digest,context=context,
        files=(intake.PackageFile(path='source.step',source=source),),root_source_id='cad',
        readers=(intake.ReaderAssignment(source_id='cad',capability=spec.reader),),
        limits=intake.IntakeLimits(max_bytes=max(len(data),134217728)))
    def inspect(invocation):
        if invocation.originals['cad'] != data:
            raise ValueError('STEP inspector received different bytes')
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TColStd import TColStd_SequenceOfAsciiString
        from OCP.IFSelect import IFSelect_RetDone
        reader=STEPControl_Reader()
        if reader.ReadFile(str(path))!=IFSelect_RetDone:raise ValueError('STEP unit reader failed')
        lengths,angles,solid_angles=(TColStd_SequenceOfAsciiString() for _ in range(3))
        reader.FileUnits(lengths,angles,solid_angles)
        unit_names=tuple(dict.fromkeys(lengths.Value(i).ToCString() for i in range(1,lengths.Length()+1)))
        return intake.InspectionReport(record_id='step-inspection',revision=digest,scope=invocation.scope,
            format='step_part21',version=version,
            units=tuple(intake.UnitEvidence(unit=name,scope='file',basis='file',
                detail='OpenCascade STEPControl_Reader.FileUnits reports shape representation length units. Multiple unequal units remain conflicted at file scope.') for name in unit_names),
            limitations=('Geometry was loaded by CadQuery. Dependency inventory and original topology/open-shell inspection remain unchecked.',))
    def entity(key,kind,name=None):
        return formats.SourceEntity(source=binding,document_id='step-document:'+digest,configuration=None,
            entity_id=key,kind=kind,identity_basis='source_neutral_id',display_name=name)
    definitions={p['id']:entity(p['id'],'definition',p['name']) for p in actual['parts']}
    occurrences={o['id']:entity(o['id'],'occurrence',o['name']) for o in actual['instances']}
    document=entity('step-document','document',path.name)
    # Preserve original tree/path information separately; never label a grouping
    # node as an additional physical part. Physical registry poses are world poses.
    hierarchy={n['id']:n for n in actual['hierarchy']}
    def instance_path(item):
        lineage=[];node=item['node_id'];seen=set()
        while node:
            if node in seen:raise ValueError('Interpreter hierarchy contains a cycle')
            seen.add(node);lineage.append(node);node=hierarchy[node]['parent_id']
        return (*reversed(lineage),item['id'])
    def semantics(call):
        instances=tuple(formats.NativeInstance(occurrence=occurrences[o['id']],definition=definitions[o['part_id']],
            parent=None,instance_path=instance_path(o),configuration_state='active',
            local_transform=RigidPose(parent_frame_id='world',child_frame_id='frame:'+o['id'],
                matrix=tuple(v for row in o['placement_world'] for v in row))) for o in actual['instances'])
        return formats.SemanticReport(record_id='step-semantics',revision=digest,scope=call.scope,
            entities=(document,*definitions.values(),*occurrences.values()),instances=instances,
            fields=tuple(formats.FieldOutcome(field=f,status='partial' if f=='assembly_tree' else 'recognized' if f in supported else 'unsupported',
                scope='Imported physical occurrence inventory',detail='Original neutral hierarchy paths retained; physical occurrences expressed in the world frame. Grouping-node ownership is not inferred.' if f=='assembly_tree' else
                'Read from the exact STEP import' if f in supported else 'Not extracted by this STEP provider') for f in formats.SEMANTIC_FIELDS),
            limitations=('Neutral source identities are revision-local. Original hierarchy is retained in the interpreter report and instance paths; physical registry is flat.',
                'No native constraints, feature history, PMI, material assignment or suppression inventory is recovered.'))
    def geometry(call):
        artifact=ArtifactReference(artifact_id='captured-step',location=str(path),media_type='model/step',
            content_sha256=digest,byte_count=len(data))
        report=formats.GeometryReport(record_id='step-geometry',revision=digest,scope=call.source.scope,
            semantics=call.semantics.as_reference(),basis='original',assets=(formats.GeometryAsset(subject=document,
                artifact=artifact,format='step',representation='neutral_geometry',frame_id='step-document-frame',
                normalization_basis='STEP importer converts declared units to mm; original artifact bytes are unchanged.'),),
            field=formats.FieldOutcome(field='geometry',status='recognized',scope='Captured STEP document',detail='Actual CAD-kernel import'),
            limitations=('The artifact remains the original STEP; consumers must apply per-occurrence world poses once.',))
        return formats.GeometryOutput(report,{artifact.artifact_id:data})
    driver=formats.BoundAdapter(spec,inspect=inspect,read_semantics=semantics,read_geometry=geometry)
    originals={'cad':data}
    progress('cad_intake_validation',None)
    preserved=intake.validate_cad_intake(source_request,originals,
        inspectors=formats.intake_inspectors(source_request,registry,(state,),{spec.record_id:driver}))
    progress('cad_intake_validation',preserved)
    progress('cad_native_adapter',None)
    adapted=formats.adapt_cad(formats.AdapterRequest(record_id='step-adapter-request',revision=digest,
        intake=preserved.result,registry=registry,runtimes=(state,),max_output_bytes=max(len(data),134217728)),originals,drivers={spec.record_id:driver})
    if adapted.result.failure:raise ValueError(str(adapted.result.failure))
    progress('cad_native_adapter',adapted)
    progress('cad_structure',None)
    structured=structure.build_assembly_structure(structure.StructureRequest(record_id='step-structure',revision=digest,
        adapter=adapted.result,world_frame_id='world'),adapted)
    progress('cad_structure',structured)
    progress('cad_metadata',None)
    props=metadata.build_cad_metadata(metadata.MetadataRequest(record_id='step-metadata',revision=digest,adapter=adapted.result),adapted)
    progress('cad_metadata',props)
    report=catalog.InterpreterEvidence(record_id='step-interpreter-report',revision=digest,source=binding,
        report_json=json.dumps(actual,ensure_ascii=False,allow_nan=False))
    mapping=VersionedRecord(record_id='step-source-geometry-map',revision=report.fingerprint()+':'+stamp()).as_reference()
    links=tuple(catalog.DefinitionGeometryLink(definition_id=d.definition_id,report=report.as_reference(),
        interpreter_part_id=d.source.entity_id,local_frame_id='definition-frame:'+d.definition_id,evidence=(mapping,))
        for d in structured.result.structure.definitions)
    context=context.validated_replace(dependencies=(*context.dependencies,structured.result.as_reference(),
        props.result.as_reference(),report.as_reference(),mapping))
    progress('cad_task_parts',None)
    cat=catalog.build_part_catalog(catalog.CatalogRequest(record_id='step-catalog',revision=digest,
        structure=structured.result,metadata=props.result,interpreter_reports=(report,),geometry_links=links,current_context=context),structured,props)
    progress('cad_task_parts',cat)
    local_frames={l.definition_id:l.local_frame_id for l in links}
    placements=tuple(features.GeometryPlacement(occurrence_id=o.occurrence_id,
        occurrence_from_geometry=identity(o.world_transform.child_frame_id,local_frames[o.definition_id]),evidence=(mapping,))
        for o in structured.result.structure.occurrences if o.definition_id and o.world_transform)
    progress('cad_task_features',None)
    feature_package=features.build_part_features(features.FeatureRequest(record_id='step-features',revision=digest,
        catalog=cat.result,engine=features.engine_stamp(),placements=placements),cat)
    progress('cad_task_features',feature_package)
    progress('cad_coverage',None)
    cv=coverage.build_interpretation_coverage(coverage.CoverageRequest(record_id='step-coverage',revision=digest,
        owner_sha256=coverage.owner_stamp(),intake=preserved.result,adapters=adapted.result,structure=structured.result,
        metadata=props.result,catalogue=cat.result,features=feature_package.result),
        coverage.CoverageRuntime((preserved,adapted,structured,props,cat,feature_package)))
    progress('cad_coverage',cv)
    return StepPreparation(context,source,actual,preserved,adapted,structured,props,cat,feature_package,cv,placements)
