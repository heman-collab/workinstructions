"""Run the original envelope proposal owner from retained reports, without replaying CAD stages."""
import argparse
import json
from pathlib import Path
from work_instruction.assembly_scene_adapter import SceneResult
from work_instruction.assembly_interfaces import ConnectionResult
from cad_physical_properties import PropertyResult
from work_instruction.planning_settings import SettingsSnapshot
from work_instruction.proposal_input_bridge import envelope_model,proposal_inputs
from work_instruction.cad_sequence_proposal import ProposalRequest,propose_sequence
from work_instruction.review_draft import publish_review

def continue_review(directory,title):
    scene=SceneResult.model_validate_json((directory/'wi_scene.json').read_bytes())
    physical=PropertyResult.model_validate_json((directory/'cad_task_properties.json').read_bytes())
    connections=ConnectionResult.model_validate_json((directory/'wi_interfaces.json').read_bytes())
    settings=SettingsSnapshot.model_validate_json((directory/'wi_settings.json').read_bytes())
    model=envelope_model(scene)
    refs={r.record_id:r for r in model.context.dependencies}
    for record in (scene,physical,connections):refs[record.record_id]=record.as_reference()
    context=model.context.validated_replace(dependencies=tuple(refs.values()))
    model=model.validated_replace(record_id=model.record_id+':review',context=context)
    request=ProposalRequest(record_id=directory.name+':wi_auto:review-recovery',revision='1',
        context=context,model=model,settings=settings,**proposal_inputs(scene,physical,connections))
    result=propose_sequence(request)
    (directory/'wi_auto-review-request.json').write_text(request.model_dump_json(indent=2),encoding='utf-8')
    path=directory/'wi_auto.json';temporary=path.with_suffix('.json.tmp')
    temporary.write_text(result.model_dump_json(indent=2),encoding='utf-8');temporary.replace(path)
    data=publish_review(path,directory,title)
    archive=directory.parents[2]/'conveyor-review-draft';publish_review(path,archive,title)
    print(json.dumps({'profile':data['profile'],'steps':len(data['steps']),'termination':data['termination'],
        'unresolved_core':data['unresolved_core'],'artifact':str(archive/'instructions.html')}),flush=True)
    return data

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path);parser.add_argument('--title',default='Conveyor assembly — engineering review draft')
    args=parser.parse_args();continue_review(args.directory,args.title)
