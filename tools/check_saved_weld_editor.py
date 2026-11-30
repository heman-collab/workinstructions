"""Acceptance check in isolated storage; never edits the user's live joints."""
import json
import shutil
from hashlib import sha256
from pathlib import Path
from work_instruction.standalone import Store

def main():
    job='566bd7577ff94d399ee8805d622cc18b';revision='12b962342d9a415aa857444d3792fd3b'
    source=Path('outputs/standalone')/job/revision/'cad-proposed-pipeline'
    root=Path('outputs/qa-weld-editor');folder=root/job/revision/'cad-proposed-pipeline'
    folder.mkdir(parents=True,exist_ok=True)
    for name in ('weld-suggestions.json','wi_auto.json','user-declarations.json','draft-input-manifest.json'):
        shutil.copyfile(source/name,folder/name)
    (root/job/'job.json').write_text(json.dumps({'id':job,'status':'ready','revisions':[
        {'id':revision,'mode':'native','status':'draft_pending_checks'}]}),encoding='utf-8')
    original=sha256((folder/'wi_auto.json').read_bytes()).hexdigest()
    store=Store(root)
    try:
        before=store.weld_candidates(job,revision)
        rows=[{k:j[k] for k in ('joint_id','size_mm','length_mm','side','notes','disposition')} for j in before['joints']]
        rows[0].update(size_mm=7,length_mm=42,side='Outside',notes='QA isolated edit')
        rows[1]['disposition']='rejected'
        saved=store.weld_candidates(job,revision,{'revision':before['revision'],'joints':rows})
        assert saved['joints'][0]['size_mm']==7
        assert saved['joints'][1]['disposition']=='rejected'
        html=(root/job/revision/'instructions.html').read_text(encoding='utf-8')
        assert '7 mm nominal fillet weld' in html and '42 mm' in html
        data=json.loads((root/job/revision/'instructions.json').read_text(encoding='utf-8'))
        assert len(data['steps'])==18 and not data['release_authorized']
        assert all(s['tooling']==s['support']==s['safety']=='' for s in data['steps'])
        assert sha256((folder/'wi_auto.json').read_bytes()).hexdigest()==original
        try:store.weld_candidates(job,revision,{'revision':before['revision'],'joints':rows})
        except ValueError as exc:assert 'Reload' in str(exc)
        else:raise AssertionError('Stale edit accepted')
    finally:store.executor.shutdown()
    reopened=Store(root)
    try:assert reopened.weld_candidates(job,revision)['joints'][0]['size_mm']==7
    finally:reopened.executor.shutdown()
    result={'status':'passed','isolated_storage':str(root),'checks':['size length side persist',
        'rejected joint removed from steps','HTML and JSON updated','blank fields retained',
        'native sequence hash unchanged','stale edits rejected','edits survive backend reload']}
    Path('docs/CONVEYOR_WELD_EDITOR_ACCEPTANCE.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))

if __name__=='__main__':main()
