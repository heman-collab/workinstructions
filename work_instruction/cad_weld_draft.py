"""Source-bound CAD welding draft pipeline; never grants production approval.

Retains CAD owners and the native sequence. Generates backend-owned action
scopes, then expands that sequence into editable, explicitly proposed welds.
"""
from hashlib import sha256
import html
import json
import os
from pathlib import Path

from .assembly_contracts import RigidPose
from .assembly_interfaces import ConnectionResult
from .cad_sequence_proposal import ProposalResult, propose_sequence
from .geometry_actions import (ActionScope, GeometryPolicy, GeometryRequest,
    OrientationInput, generate_geometry_actions, owner_stamp)
from .review_declarations import ReviewDeclarations
from .review_draft import render_review, envelope_diagram
from .weld_suggestions import WeldSuggestions


def action_request(connections):
    """CAD orientation and exact population are computational proposal inputs."""
    scene = connections.request.scene
    world = scene.request.catalog.request.structure.request.world_frame_id
    evidence = (scene.as_reference(), connections.as_reference())
    scopes = tuple(ActionScope(record_id='cad-position:'+o.original.occurrence_id,
        revision=scene.revision, occurrence_ids=(o.original.occurrence_id,),
        query_ids=tuple(a.query.query_id for a in connections.answers
            if o.original.occurrence_id in (a.query.occurrence_a, a.query.occurrence_b)),
        evidence=evidence) for o in scene.occurrences)
    return GeometryRequest(record_id='cad-draft-actions', revision=scene.revision,
        connections=connections,
        orientation=OrientationInput(record_id='cad-source-orientation', revision=scene.revision,
            scene=scene.as_reference(), evidence=evidence,
            pose=RigidPose(parent_frame_id=world, child_frame_id='cad-draft-oriented-world',
                matrix=(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1))),
        scopes=scopes, policy=GeometryPolicy(record_id='cad-draft-budget',
            revision=scene.revision, max_scopes=max(1,len(scopes)), max_directions=1000,
            evidence=evidence), evidence=evidence, owner_sha256=owner_stamp())


def edit_suggestions(current, payload):
    if not isinstance(payload,dict) or set(payload) != {'revision','joints'}:
        raise ValueError('Supply the current revision and edited joint list.')
    if payload['revision'] != current.revision:
        raise ValueError('These joints changed. Reload them before saving.')
    if not isinstance(payload['joints'],list): raise ValueError('Expected a joint list.')
    allowed = {'joint_id','size_mm','length_mm','side','notes','disposition'}
    known = {j.joint_id:j for j in current.joints}
    changed = []
    seen = set()
    for row in payload['joints']:
        if not isinstance(row,dict) or set(row)-allowed:raise ValueError('Only weld details may be edited.')
        identity = row.get('joint_id')
        if identity not in known or identity in seen:raise ValueError('Unknown or repeated joint.')
        seen.add(identity)
        values = {k:v for k,v in row.items() if k!='joint_id'}
        if values.get('disposition') != 'rejected':values['disposition']='edited'
        changed.append(known[identity].validated_replace(**values))
    if seen != set(known):raise ValueError('Retain every candidate; mark unwanted joints rejected.')
    # Stable order and preserved CAD identities, faces and provenance.
    by_id = {j.joint_id:j for j in changed}
    ordered = tuple(by_id[j.joint_id] for j in current.joints)
    revision = sha256(json.dumps([j.model_dump(mode='json') for j in ordered],sort_keys=True).encode()).hexdigest()
    return current.validated_replace(revision=revision,joints=ordered)


def build_steps(proposal, suggestions, base_steps):
    known = set(proposal.request.model.occurrence_ids())
    if any(not set(j.occurrence_ids)<=known for j in suggestions.joints):
        raise ValueError('Weld candidate belongs to a different assembly.')
    positioned = set()
    actions = []
    for step in base_steps:
        names = ', '.join(step['part_names'])
        actions.append(dict(step, action_id='position:'+step['unit_id'], kind='position',
            instruction=f'Locate {names} in the part list. Place it in the position and orientation shown in the CAD assembly. Check its alignment with the adjoining parts before proceeding.',
            depends_on=[actions[-1]['action_id']] if actions else []))
        positioned.update(step['parts'])
    # Fit up the complete assembly before any proposed weld; don't implicitly
    # lock in intermediate joints or claim a distortion-controlled weld order.
    for number,joint in enumerate(suggestions.joints,1):
        if joint.disposition=='rejected' or not set(joint.occurrence_ids)<=positioned:continue
        label=f'W{number:02}'
        a,b=joint.part_names
        actions.append(dict(number=len(actions)+1,action_id='join:'+joint.joint_id,
            kind='join',joint_id=joint.joint_id,joint_label=label,
            parts=list(joint.occurrence_ids),part_names=list(joint.part_names),
            instruction=f'Proposed weld {label}: join {a} to {b} with a {joint.size_mm:g} mm nominal fillet weld at their CAD contact interface. Confirm the candidate interface, weld side and length before welding.',
            weld_size_mm=joint.size_mm,weld_length_mm=joint.length_mm,weld_side=joint.side,
            notes=joint.notes,status='proposed — engineering review required',
            depends_on=[s['action_id'] for s in actions if s['kind']=='position' and set(s['parts'])&set(joint.occurrence_ids)],
            tooling='',support='',safety='',cad_positions=[]))
    for n,action in enumerate(actions,1):action['number']=n
    return actions


def render(proposal, suggestions, declaration):
    data,_ = render_review(proposal,title='Conveyor assembly — proposed welding instructions',
        source_sha256=sha256(proposal.model_dump_json().encode()).hexdigest(),declarations=declaration)
    data['steps'] = build_steps(proposal,suggestions,data['steps'])
    data.update(draft_pipeline_complete=not bool(proposal.unresolved_core),
        weld_suggestions_reference=suggestions.as_reference().model_dump(mode='json'),
        weld_suggestions=[j.model_dump(mode='json') for j in suggestions.joints],
        production_pipeline_complete=False,physical_validation='not_assessed',
        blank_fields_status='deferred_by_user_not_validated')
    data['unresolved_facts']=[v for v in data['unresolved_facts'] if not v.startswith('Saved mating-analysis limits')]
    data['unresolved_facts'].append('CAD contacts are proposed weld locations, not approved weld seams. Weld sequence, side, length, size basis and procedure require review.')
    e=html.escape
    names={o:n for j in suggestions.joints for o,n in zip(j.occurrence_ids,j.part_names)}
    for step in data['steps']:
        names.update(zip(step['parts'],step['part_names']))
    joint_rows=''.join('<tr><td>W'+f'{n:02}'+'</td><td>'+e(' ↔ '.join(j.part_names))+'</td><td>'+f'{j.size_mm:g} mm'+'</td><td>'+(f'{j.length_mm:g} mm' if j.length_mm is not None else 'To confirm')+'</td><td>'+e(j.side or 'To confirm')+'</td><td>'+e(j.disposition)+'</td></tr>' for n,j in enumerate(suggestions.joints,1))
    sections=[]
    for step in data['steps']:
        caption=('Position '+', '.join(step['part_names'])) if step['kind']=='position' else (step['joint_label']+' · '+ ' to '.join(step['part_names']))
        detail=''
        if step['kind']=='join':
            detail='<p>Length: '+(f"{step['weld_length_mm']:g} mm" if step['weld_length_mm'] is not None else 'To confirm')+' · Side: '+e(step['weld_side'] or 'To confirm')+'</p><p>'+e(step['notes'])+'</p>'
        sections.append(f'<section><h2>{step["number"]}. {e(caption)}</h2><p>{e(step["instruction"])}</p>{detail}<table class="blanks"><tr><th>Tooling</th><td></td></tr><tr><th>Support</th><td></td></tr><tr><th>Safety</th><td></td></tr></table></section>')
    doc='''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Conveyor welding instructions — review draft</title><style>body{margin:0;background:#eef3f5;color:#183340;font:17px/1.6 system-ui}main{max-width:980px;margin:24px auto;background:white;padding:28px}h1,h2{line-height:1.3;overflow-wrap:anywhere}h2{font-size:22px}section{padding:18px 0;border-bottom:1px solid #ccd8dc;break-inside:avoid}.banner{padding:18px;background:#fff2cd}table{border-collapse:collapse;width:100%;table-layout:fixed;font-size:14px}th,td{text-align:left;border-bottom:1px solid #ccd8dc;padding:8px;overflow-wrap:anywhere}.blanks th{width:25%}details{margin:20px 0}@media(max-width:600px){main{padding:16px;margin:0}table{font-size:12px}td,th{padding:4px}}@media print{body{background:white}main{margin:0;padding:0}}</style></head><body><main><p>STONAIR · Work instructions</p><h1>Conveyor assembly and proposed welds</h1><div class="banner"><strong>ENGINEERING-REVIEW DRAFT · NOT RELEASED FOR PRODUCTION</strong><p>Fit-up order comes from the CAD sequence planner. Weld locations below are contact-based suggestions. They need review before use on the shop floor.</p></div><section><h2>How to read this draft</h2><p>First position all nine parts in the proposed order. Then review the numbered weld joints. W01–W10 identify joints; they are not an approved welding order.</p><p>Your joining instruction: 1/4 inch (6.35 mm) nominal fillet weld. Tooling, support and safety fields are intentionally blank as requested.</p></section>'''
    doc+=envelope_diagram(proposal,lambda o:names.get(o,o))
    doc+='<section><h2>Proposed weld joint list</h2><p>Edit these suggestions in the Work Instructions tab. Reject any contact that should not be welded. Side and length are left open unless you supply them.</p><table><thead><tr><th>Joint</th><th>Parts</th><th>Size</th><th>Length</th><th>Side</th><th>Status</th></tr></thead><tbody>'+joint_rows+'</tbody></table></section>'
    doc+=''.join(sections)+'<details><summary>Unresolved engineering checks and source records</summary><ul>'+''.join('<li>'+e(s)+'</li>' for s in data['unresolved_facts'])+'</ul><p>Candidate record: '+e(suggestions.record_id)+' · '+e(suggestions.revision)+'</p></details></main></body></html>'
    return data,doc


def publish(directory, suggestions=None):
    directory=Path(directory)
    suggestions=suggestions or WeldSuggestions.model_validate_json((directory/'weld-suggestions.json').read_bytes())
    manifest=json.loads((directory/'draft-input-manifest.json').read_text(encoding='utf-8'))
    for name,digest in manifest['files'].items():
        if sha256((directory/name).read_bytes()).hexdigest()!=digest:raise ValueError('Draft source changed: '+name)
    if suggestions.scene.model_dump(mode='json')!=manifest['scene']:raise ValueError('Draft uses different CAD geometry.')
    proposal=ProposalResult.model_validate_json((directory/'wi_auto.json').read_bytes())
    declaration=ReviewDeclarations.model_validate_json((directory/'user-declarations.json').read_bytes())
    if suggestions.declaration!=declaration.as_reference():raise ValueError('Draft uses a different weld declaration.')
    data,doc=render(proposal,suggestions,declaration)
    for name,value in [('instructions.html',doc),('instructions.json',json.dumps(data,indent=2)),('weld-suggestions.json',suggestions.model_dump_json(indent=2))]:
        target=directory/name
        temporary=target.with_suffix(target.suffix+'.tmp')
        temporary.write_text(value,encoding='utf-8');os.replace(temporary,target)
    return data


def run(retained,output):
    retained,output=Path(retained),Path(output)
    suggestions=WeldSuggestions.model_validate_json((output/'weld-suggestions.json').read_bytes())
    connections=ConnectionResult.model_validate_json((retained/'wi_interfaces.json').read_bytes())
    if suggestions.scene!=connections.request.scene.as_reference():raise ValueError('Stale CAD weld candidates')
    print('Running native geometry action planning',flush=True)
    geometry=generate_geometry_actions(action_request(connections))
    (output/'wi_geometry_actions.json').write_text(geometry.model_dump_json(indent=2),encoding='utf-8')
    saved=ProposalResult.model_validate_json((retained/'wi_auto.json').read_bytes())
    print('Running native sequence proposal from retained inputs',flush=True)
    proposal=propose_sequence(saved.request)
    (output/'wi_auto.json').write_text(proposal.model_dump_json(indent=2),encoding='utf-8')
    (output/'user-declarations.json').write_bytes((retained/'user-declarations.json').read_bytes())
    (output/'draft-input-manifest.json').write_text(json.dumps({'scene':suggestions.scene.model_dump(mode='json'),
        'files':{name:sha256((output/name).read_bytes()).hexdigest() for name in ('wi_auto.json','user-declarations.json')}}),encoding='utf-8')
    print('Building source-bound position and weld actions; rendering English draft',flush=True)
    data=publish(output,suggestions)
    report={'schema_version':'cad-weld-draft-pipeline/1','cad_restarted':False,
        'retained_directory':str(retained.resolve()),'draft_pipeline_complete':data['draft_pipeline_complete'],
        'production_pipeline_complete':False,'release_authorized':False,
        'stages':[{'owner':'cad_mating_analysis','status':'completed','artifact':'weld-suggestions.json'},
            {'owner':'wi_geometry_actions','status':'completed','artifact':'wi_geometry_actions.json'},
            {'owner':'wi_auto','status':'completed','artifact':'wi_auto.json'},
            {'owner':'cad_weld_draft','status':'completed','artifact':'instructions.json'}],
        'steps':len(data['steps']),'weld_candidates':len(suggestions.joints),
        'genuine_blockers':data['unresolved_facts']}
    (output/'draft-pipeline-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)
    return report


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('retained');parser.add_argument('output')
    args=parser.parse_args();run(args.retained,args.output)
