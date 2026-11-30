"""Publish a requested review from a live run without restarting its worker."""
import argparse
import json
import time
from pathlib import Path
from work_instruction.review_draft import publish_review

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('directory',type=Path)
parser.add_argument('--title',default='Assembly work instruction review')
args=parser.parse_args()
path=args.directory/'wi_auto.json'
last=None
while not path.exists():
    report=args.directory/'workflow-status.json'
    if report.exists():
        data=json.loads(report.read_text(encoding='utf-8'))
        stages=data.get('stages',[])
        state=(stages[-1] if stages else {}).get('owner'),(stages[-1] if stages else {}).get('status')
        if state!=last:print(json.dumps({'waiting_for_proposal':True,'stage':state}),flush=True);last=state
        if data.get('status') in {'stopped','failed'}:raise SystemExit('Run ended without a native proposal')
    time.sleep(5)
result=publish_review(path,args.directory,args.title)
archive=args.directory.parents[2]/'conveyor-review-draft'
publish_review(path,archive,args.title)
print(json.dumps({'published':str(archive/'instructions.html'),'steps':len(result['steps']),'termination':result['termination']}),flush=True)
