"""Editable weld hypotheses from the existing CAD mating kernel.

Contact geometry supplies candidates, not welding design approval. Nominal weld
size comes only from the user's declaration; length and side remain editable.
"""
import json
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from typing import Literal
from pydantic import Field
import cad_mating_analysis as mating
from .assembly_contracts import VersionedRecord, RecordReference
from .contract_core import ContractModel
from .assembly_scene_adapter import SceneResult, _registry_check, _geometry_specs


class WeldSuggestion(ContractModel):
    joint_id: str
    occurrence_ids: tuple[str, str]
    part_names: tuple[str, str]
    face_pairs: tuple[tuple[str, str], ...]
    query_id: str
    weld_type: Literal['fillet'] = 'fillet'
    size_mm: float = Field(gt=0, allow_inf_nan=False)
    length_mm: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    side: str = ''
    notes: str = ''
    disposition: Literal['proposed', 'edited', 'rejected'] = 'proposed'
    basis: Literal['measured_boundary_proximity_not_weld_design'] = 'measured_boundary_proximity_not_weld_design'


class WeldSuggestions(VersionedRecord):
    schema_version: Literal['cad-weld-suggestions/1'] = 'cad-weld-suggestions/1'
    scene: RecordReference
    source_sha256: str
    declaration: RecordReference
    settings: mating.MatingSettings
    kernel: mating.KernelReport
    joints: tuple[WeldSuggestion, ...]
    physical_approval: Literal[False] = False


def suggestions_from_pairs(pairs, names, queries, size_mm):
    result=[]
    for pair in pairs:
        if pair.status not in {'assessed', 'partial'}:continue
        contacts=tuple(o.face_ids for o in pair.observations if 'boundary_proximity' in o.relations)
        if not contacts:continue
        identity='W-'+sha256('|'.join(sorted(pair.occurrence_ids)).encode()).hexdigest()[:10]
        result.append(WeldSuggestion(joint_id=identity, occurrence_ids=pair.occurrence_ids,
            part_names=tuple(names[k] for k in pair.occurrence_ids), face_pairs=contacts,
            query_id=queries[frozenset(pair.occurrence_ids)], size_mm=size_mm,
            notes='Suggested from measured CAD contact. Confirm the weld location, side and length.'))
    return tuple(result)


def analyze(directory, output, declaration, progress=print):
    directory, output=Path(directory), Path(output)
    scene=SceneResult.model_validate_json((directory/'wi_scene.json').read_bytes())
    source=next(s for s in scene.request.sources if s.source_id=='cad')
    content=Path(source.location).read_bytes()
    if sha256(content).hexdigest()!=source.content_sha256:raise ValueError('CAD source changed')
    shapes=mating._read_step_shapes(content)
    specs={base['definition_id']:(record,raw) for (base,report,raw),record in zip(_geometry_specs(scene.request),scene.geometry,strict=True)}
    definitions={d.definition.definition_id:d for d in scene.request.catalog.catalog.definitions}
    verified={}; loads=[]; world={}; names={}
    for item in scene.occurrences:
        original=item.original; record,raw=specs[original.definition_id]
        if record.status!='loaded' or item.world_geometry_pose is None:raise ValueError('Verified solid/pose unavailable')
        shape=shapes[record.interpreter_part_id]
        if record.definition_id not in verified:
            progress('Checking geometry: '+str(definitions[record.definition_id].original_name),flush=True)
            _registry_check(shape,record,raw);verified[record.definition_id]=shape
        location=mating._location(item.world_geometry_pose)
        faces=tuple(f.moved(location) for f in shape.Faces())
        face_ids=tuple(f['id'] for f in raw['faces'])
        if len(faces)!=len(face_ids):raise ValueError('Face registry changed')
        loads.append(mating.OccurrenceLoad(occurrence_id=original.occurrence_id,
            definition_id=original.definition_id,status='loaded_solid',world_geometry_pose=item.world_geometry_pose,
            face_ids=face_ids,issue=None))
        world[original.occurrence_id]=(shape.moved(location),faces)
        names[original.occurrence_id]=definitions[original.definition_id].original_name or original.definition_id
    # Reuse saved numerical tolerances; increase only the previously zero work
    # budgets enough to cover this exact retained assembly.
    connections=json.loads((directory/'wi_interfaces.json').read_bytes())
    settings=mating.MatingSettings.model_validate(connections['request']['mating']['request']['settings'])
    pair_count=len(loads)*(len(loads)-1)//2
    face_count=sum(len(a.face_ids)*len(b.face_ids) for a,b in combinations(loads,2))
    settings=settings.validated_replace(max_instance_pairs=pair_count,max_face_pairs=face_count)
    progress(f'Analyzing {pair_count} part pairs / up to {face_count} face pairs',flush=True)
    pairs=mating._analyze_pairs(loads,world,settings)
    queries={frozenset((q['occurrence_a'],q['occurrence_b'])):q['query_id'] for q in connections['request']['queries']}
    joints=suggestions_from_pairs(pairs,names,queries,declaration.nominal_size_mm)
    result=WeldSuggestions(record_id='weld-suggestions:'+source.content_sha256,revision='1',
        scene=scene.as_reference(),source_sha256=source.content_sha256,declaration=declaration.as_reference(),
        settings=settings,kernel=mating.KernelReport(loads=tuple(loads),input_imports=1,
            definition_registries_checked=len(verified),pairs=pairs),joints=joints)
    output.mkdir(parents=True,exist_ok=True)
    (output/'weld-suggestions.json').write_text(result.model_dump_json(indent=2),encoding='utf-8')
    progress(f'Generated {len(joints)} editable weld-joint suggestions',flush=True)
    return result
