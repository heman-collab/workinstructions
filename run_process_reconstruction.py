"""Stage 2 only: consume saved Stage 1 JSON and reconstruct process candidates."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'backend'))
from domain_packs.mechanical.reconstruction import reconstruct

def run(parsed_path, output, *, product_name='Mechanical product', context='generic'):
    parsed=json.loads(Path(parsed_path).read_text(encoding='utf-8-sig'))
    result=reconstruct(parsed,product_name=product_name,product_context=context,prepare_discovery=False)
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    (output/'02_manufacturing_processes.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--parsed-bom',required=True,type=Path)
    p.add_argument('--output',type=Path,default=ROOT/'outputs/stage2-latest')
    p.add_argument('--product-name',default='Mechanical product')
    p.add_argument('--context',choices=['generic','battery'],default='generic')
    a=p.parse_args();result=run(a.parsed_bom,a.output,product_name=a.product_name,context=a.context)
    print(json.dumps(result['summary'],indent=2))
