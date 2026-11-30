"""Run only BOM intake and description/material/chemistry interpretation."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'backend'))
from app.services.bom_parser import parse_bom

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bom',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/description-understanding')
    args=parser.parse_args()
    # Keep the legacy convenience artifact, but never overwrite the input itself.
    if (args.output/'interpreted_bom.json').resolve() == args.bom.resolve():
        raise ValueError('BOM output would overwrite the source')
    result=parse_bom(args.bom)
    from work_instruction.bom_intake_reporting import publish_intake
    receipt=publish_intake(args.bom,args.output,result)
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'interpreted_bom.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({**result['description_understanding_summary'], 'publication':receipt.model_dump(mode='json')},indent=2))
    return receipt

if __name__=='__main__':main()
