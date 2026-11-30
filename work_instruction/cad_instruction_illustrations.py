"""Program 28: deterministic static CAD tessellation illustrations.

Supplied geometry is projected, never reconstructed or substituted. This bounded
backend supports common-root-frame triangle meshes and orthographic views only.
It does not interpolate motion, infer tool envelopes, or certify visibility.
"""
from __future__ import annotations
from hashlib import sha256
from html import escape
from textwrap import wrap
from pathlib import Path
from collections import OrderedDict
from threading import RLock
from typing import Annotated, Literal
from pydantic import Field, field_validator, model_validator
from . import assembly_recipe_adapter as adapter
from .assembly_contracts import (ArtifactReference, IllustrationAsset, IllustrationManifest,
    IllustrationRequest, RecordReference, RigidPose, VersionedRecord)
from .contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, Sha256, Text, canonical_json_bytes, unique

OWNER_ID = 'wi_illustrations'
_RESULTS = OrderedDict()
_LOCK = RLock()


def _key(value):
    return sha256(canonical_json_bytes(value.model_dump(mode='json') if hasattr(value,'model_dump') else value)).hexdigest()
Vector = tuple[FiniteNumber, FiniteNumber, FiniteNumber]
Triangle = tuple[NonnegativeInteger, NonnegativeInteger, NonnegativeInteger]


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class CadMesh(VersionedRecord):
    object_id: Identifier
    source_object: RecordReference
    geometry_key: Text
    local_frame_id: Identifier
    vertices_mm: Annotated[tuple[Vector, ...], Field(min_length=3, max_length=100000)]
    triangles: Annotated[tuple[Triangle, ...], Field(min_length=1, max_length=200000)]
    tessellation_evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    unit: Literal['mm'] = 'mm'

    @model_validator(mode='after')
    def mesh_integrity(self):
        for t in self.triangles:
            if len(set(t)) != 3 or max(t) >= len(self.vertices_mm):
                raise ValueError('Invalid mesh triangle indices')
            a,b,c = (self.vertices_mm[i] for i in t)
            u,v = tuple(b[i]-a[i] for i in range(3)), tuple(c[i]-a[i] for i in range(3))
            cross = (u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
            if not any(cross): raise ValueError('Degenerate mesh triangle')
        return self


class AssetDeclaration(ContractModel):
    step_id: Identifier
    required: bool
    reason: Text


class IllustrationBuildRequest(VersionedRecord):
    recipe: adapter.RecipeResult
    meshes: tuple[CadMesh, ...]
    assets: tuple[AssetDeclaration, ...]
    projection: Literal['xy', 'xz', 'yz'] = 'xy'
    owner_sha256: Sha256

    @field_validator('recipe', mode='wrap')
    @classmethod
    def exact_recipe(cls, value, handler): return adapter.verified_recipe(value)

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale illustration owner')
        if self.recipe.handoff is None: raise ValueError('Illustrations require a canonical recipe')
        unique((m.object_id for m in self.meshes), 'mesh objects')
        unique((m.record_id for m in self.meshes), 'mesh identities')
        unique((a.step_id for a in self.assets), 'asset declarations')
        if {a.step_id for a in self.assets} != {s.step_id for s in self.recipe.handoff.recipe.steps}:
            raise ValueError('Every step needs an explicit required/optional asset declaration')
        return self


class ObjectView(ContractModel):
    object_id: Identifier
    category: Literal['occurrence', 'tool', 'fixture']
    source: RecordReference
    mesh: RecordReference
    placement: RigidPose
    highlighted: bool


class ViewFrame(ContractModel):
    phase: Literal['before', 'after']
    state: RecordReference
    objects: tuple[ObjectView, ...]


class SvgAsset(ContractModel):
    asset: IllustrationAsset
    svg: Text
    frames: tuple[ViewFrame, ...]
    visual_review: Literal['pending'] = 'pending'

    @model_validator(mode='after')
    def exact_bytes(self):
        self.asset.artifact.assert_bytes(self.svg.encode('utf-8'))
        return self


class IllustrationBuildResult(VersionedRecord):
    request: IllustrationBuildRequest
    manifest: IllustrationManifest
    images: tuple[SvgAsset, ...]
    omissions: tuple[Text, ...]
    limitations: tuple[Text, ...]
    release_authorized: Literal[False] = False


def occurrence_source(occurrence, context):
    source = next(s for s in context.sources if s.source_id == occurrence.source_id)
    binding={'occurrence':occurrence.model_dump(mode='json'),'source':source.model_dump(mode='json')}
    return RecordReference(record_id=occurrence.occurrence_id, revision=source.revision, record_sha256=sha256(canonical_json_bytes(binding)).hexdigest())


def _point(pose, vertex):
    m = pose.matrix
    return tuple(sum(m[4*i+j]*vertex[j] for j in range(3))+m[4*i+3] for i in range(3))


def _svg(request, frames, title):
    axes = {'xy':(0,1), 'xz':(0,2), 'yz':(1,2)}[request.projection]
    meshes = {m.as_reference():m for m in request.meshes}
    world = {(i,o.object_id): tuple(_point(o.placement,v) for v in meshes[o.mesh].vertices_mm)
        for i,f in enumerate(frames) for o in f.objects}
    all_points = [p for vertices in world.values() for p in vertices]
    lo = [min(p[a] for p in all_points) for a in axes]
    hi = [max(p[a] for p in all_points) for a in axes]
    scale = min(380/max(hi[0]-lo[0],1e-9), 250/max(hi[1]-lo[1],1e-9))
    legends = [[wrap(f'{index+1}. {obj.object_id} ({obj.category})',width=48,break_long_words=True,break_on_hyphens=False)
        for index,obj in enumerate(frame.objects)] for frame in frames]
    title_lines=wrap(title,width=100,break_long_words=True,break_on_hyphens=False)
    header_extra=20*(len(title_lines)-1)
    legend_start=max(410,150+24*max(len(f.objects) for f in frames))+header_extra
    height = legend_start+10+max(sum(20*len(lines)+10 for lines in panel) for panel in legends)
    chunks = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 {height}" role="img">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<style>text{font:16px sans-serif;fill:#17263c}polygon{stroke:#24354a;stroke-width:1;fill-opacity:.65}</style>',
        *[f'<text x="20" y="{26+20*i}">'+escape(line)+'</text>' for i,line in enumerate(title_lines)],
        f'<text x="20" y="{52+header_extra}">Static CAD target views; no validated motion. Projection '+request.projection.upper()+'; source units mm.</text>']
    for i,frame in enumerate(frames):
        offset = i*500
        chunks.append(f'<text x="{offset+20}" y="{80+header_extra}">{frame.phase.capitalize()}: planning state</text>')
        legend_y=legend_start
        for index,obj in enumerate(frame.objects):
            pts = world[i,obj.object_id]
            projected = [(offset+55+(p[axes[0]]-lo[0])*scale, 350+header_extra-(p[axes[1]]-lo[1])*scale) for p in pts]
            mesh = meshes[obj.mesh]
            fill = '#f7a440' if obj.highlighted else '#a9bed4'
            chunks.append('<g data-object="'+escape(obj.object_id,quote=True)+'"><title>'+escape(obj.object_id)+'</title>')
            for triangle in mesh.triangles:
                coords = ' '.join(f'{projected[k][0]:.3f},{projected[k][1]:.3f}' for k in triangle)
                chunks.append(f'<polygon fill="{fill}" points="{coords}"/>')
            cx,cy = projected[0]
            # Distinct callout positions avoid coincident CAD vertices hiding
            # labels; leader lines are display-only and do not move geometry.
            label_x,label_y=offset+460,110+header_extra+index*24
            chunks.append(f'<line x1="{cx:.3f}" y1="{cy:.3f}" x2="{label_x-8}" y2="{label_y-5}" stroke="#17263c"/>')
            chunks.append(f'<text x="{label_x}" y="{label_y}">{index+1}</text></g>')
            for line in legends[i][index]:
                chunks.append(f'<text x="{offset+20}" y="{legend_y}" style="font:14px monospace">'+escape(line)+'</text>')
                legend_y+=20
            legend_y+=10
    chunks.append('</svg>')
    return ''.join(chunks)


def build_illustrations(request):
    request = IllustrationBuildRequest.model_validate(request)
    handoff = request.recipe.handoff
    recipe, cat = handoff.recipe, handoff.catalogue
    covered = request.recipe.request.content.request.coverage
    journal = covered.request.journal
    states = {s.as_reference():s for s in (journal.initial, *(e.candidate for e in journal.events if e.outcome.outcome=='accepted'))}
    occurrences = {o.occurrence_id:o for o in cat.model.inputs.occurrences}
    meshes = {m.object_id:m for m in request.meshes}
    root_frames = {f.frame_id for f in cat.model.frames if f.parent_frame_id is None}
    requests, assets, images, omissions, required = [], [], [], [], []
    step_content = {s.step_id:s for s in request.recipe.step_content}
    for step, declaration in zip(recipe.steps, (next(d for d in request.assets if d.step_id==s.step_id) for s in recipe.steps)):
        contents = step_content[step.step_id].actions
        highlighted = {o.occurrence_id for c in contents for o in c.action.occurrences}
        before, after = contents[0].step.before_state, contents[-1].step.after_state
        frames, missing = [], []
        for phase,state_ref in (('before',before),('after',after)):
            views = []
            current = states[state_ref]
            for occurrence in current.occurrences:
                if occurrence.installation in {'uninstalled','removed'}: continue
                source = occurrences.get(occurrence.occurrence_id)
                mesh = meshes.get(occurrence.occurrence_id)
                if source is None or mesh is None or occurrence.placement is None:
                    missing.append(occurrence.occurrence_id+': missing source tessellation/pose'); continue
                pose = occurrence.placement
                if (mesh.source_object != occurrence_source(source,cat.context) or mesh.geometry_key != source.geometry_reference
                    or mesh.local_frame_id != pose.child_frame_id or pose.parent_frame_id not in root_frames):
                    missing.append(occurrence.occurrence_id+': stale geometry or unsupported coordinate frame'); continue
                views.append(ObjectView(object_id=occurrence.occurrence_id,category='occurrence',source=mesh.source_object,
                    mesh=mesh.as_reference(),placement=pose,highlighted=occurrence.occurrence_id in highlighted))
            # Relevant included tools/fixtures are exact environment objects;
            # state-specific manifest geometry and poses cannot be inferred.
            environments = [e.request.execution.environment for c in contents for e in covered.request.evidence
                if e.bundle.request.action == c.action.as_reference()]
            env_objects = {}
            for env in environments:
                for obj in env.objects:
                    if obj.category not in {'tool_attachment','fixture'} or obj.disposition != 'included': continue
                    if obj.object_id in env_objects and env_objects[obj.object_id] != obj:
                        missing.append(obj.object_id+': multiple tool/fixture poses in grouped step')
                    env_objects[obj.object_id] = obj
            for obj in env_objects.values():
                mesh = meshes.get(obj.object_id)
                if (mesh is None or obj.placement is None or mesh.source_object != obj.as_reference()
                    or mesh.geometry_key != obj.geometry.record_sha256 or mesh.local_frame_id != obj.placement.child_frame_id
                    or obj.placement.parent_frame_id not in root_frames):
                    missing.append(obj.object_id+': missing/stale tool or fixture geometry'); continue
                views.append(ObjectView(object_id=obj.object_id,category='tool' if obj.category=='tool_attachment' else 'fixture',
                    source=obj.as_reference(),mesh=mesh.as_reference(),placement=obj.placement,highlighted=True))
            frames.append(ViewFrame(phase=phase,state=state_ref,objects=tuple(views)))
        frame_ids = {o.placement.parent_frame_id for f in frames for o in f.objects}
        if len(frame_ids) != 1: missing.append('No single supported world frame')
        if not any(f.objects for f in frames): missing.append('No displayable CAD geometry')
        if missing:
            omissions.extend(step.step_id+': '+m for m in dict.fromkeys(missing))
            # Keep a required missing request in the manifest, bound to the
            # exact source model, rather than silently marking it optional.
        geometry = tuple(dict.fromkeys(o.mesh for f in frames for o in f.objects)) or (cat.model.as_reference(),)
        req = IllustrationRequest(record_id=request.record_id+':'+step.step_id,revision=request.fingerprint(),context=cat.context,
            recipe=recipe.as_reference(),step_id=step.step_id,actions=tuple(c.action.as_reference() for c in contents),
            occurrence_ids=tuple(sorted(highlighted)),state=after,geometry=geometry,frame_id=next(iter(frame_ids)) if len(frame_ids)==1 else 'unresolved',depiction='static')
        requests.append(req)
        if declaration.required: required.append(req.record_id)
        if missing: continue
        svg = _svg(request,tuple(frames),step.step_id+' — '+step.title)
        artifact = ArtifactReference(artifact_id=req.record_id+':svg',location='assets/'+sha256(req.record_id.encode()).hexdigest()[:20]+'.svg',
            media_type='image/svg+xml',content_sha256=sha256(svg.encode()).hexdigest(),byte_count=len(svg.encode()))
        asset = IllustrationAsset(record_id=req.record_id+':asset',revision=req.fingerprint(),context=cat.context,
            illustration_request=req.as_reference(),step_id=step.step_id,depiction='static',artifact=artifact)
        assets.append(asset); images.append(SvgAsset(asset=asset,svg=svg,frames=tuple(frames)))
    manifest = IllustrationManifest(record_id=request.record_id+':manifest',revision=request.fingerprint(),context=cat.context,
        recipe=recipe.as_reference(),requests=tuple(requests),assets=tuple(assets),required_request_ids=tuple(required),
        status='ready' if set(required)<={a.illustration_request.record_id for a in assets} else 'incomplete')
    result = IllustrationBuildResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,
        manifest=manifest,images=tuple(images),omissions=tuple(omissions),limitations=(
        'Static orthographic CAD tessellation only; no trajectory or collision approval',
        'Source qualification is supplied; tessellation is not independently reconstructed',
        'Screen/print callout legibility and occlusion review remain pending',))
    with _LOCK:
        _RESULTS[_key(result)] = result
        while len(_RESULTS)>128: _RESULTS.popitem(last=False)
    return result


def verified_illustrations(value):
    with _LOCK: result = _RESULTS.get(_key(value))
    if result is None or result.request.owner_sha256 != owner_stamp():
        raise ValueError('Altered illustration result or cold cache; explicitly reload with its owner')
    adapter.verified_recipe(result.request.recipe)
    return result


def reload_illustrations(serialized, current_request):
    saved = IllustrationBuildResult.model_validate_json(serialized)
    if saved.request != current_request or saved != build_illustrations(current_request):
        raise ValueError('Changed inputs or altered saved illustrations')
    return verified_illustrations(saved)


from . import manual_assembly_adapter as manual_adapter


class ManualIllustrationRequest(VersionedRecord):
    recipe: manual_adapter.ManualRecipeResult
    assets: tuple[AssetDeclaration,...]
    requests: tuple[IllustrationRequest,...] = ()
    images: tuple[SvgAsset,...] = ()
    owner_sha256: Sha256

    @field_validator('recipe',mode='wrap')
    @classmethod
    def native_recipe(cls,value,handler):return manual_adapter.verified_recipe(value)


class ManualIllustrationResult(VersionedRecord):
    request: ManualIllustrationRequest
    manifest: IllustrationManifest
    images: tuple[SvgAsset,...]
    omissions: tuple[Text,...]
    physical_validation: Literal['unassessed']='unassessed'
    release_authorized: Literal[False]=False


def bind_manual_illustrations(request):
    """Validate supplied authored assets; never invent CAD states or geometry."""
    request=ManualIllustrationRequest.model_validate(request)
    if request.owner_sha256!=owner_stamp():raise ValueError('Stale manual illustration owner')
    if request.recipe.handoff is None:raise ValueError('Manual illustration requires a canonical recipe')
    recipe=request.recipe.handoff.recipe
    unique((a.step_id for a in request.assets),'manual asset declarations')
    if {a.step_id for a in request.assets}!={s.step_id for s in recipe.steps}:
        raise ValueError('Every authored step needs explicit illustration scope')
    required=[]
    for asset in request.assets:
        matches=[r for r in request.requests if r.step_id==asset.step_id]
        if asset.required and not matches:raise ValueError('Required manual illustration lacks explicit source geometry/state request')
        if asset.required:required.extend(r.record_id for r in matches)
    present={i.asset.illustration_request.record_id for i in request.images}
    manifest=IllustrationManifest(record_id=request.record_id+':manifest',revision=request.fingerprint(),context=recipe.context,
        recipe=recipe.as_reference(),requests=request.requests,assets=tuple(i.asset for i in request.images),
        required_request_ids=tuple(required),status='ready' if set(required)<=present else 'incomplete')
    manifest.assert_recipe(recipe)
    return ManualIllustrationResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,
        manifest=manifest,images=request.images,omissions=tuple(a.step_id+': '+a.reason for a in request.assets
            if not any(i.asset.step_id==a.step_id for i in request.images)))
