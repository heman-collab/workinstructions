import argparse
from pathlib import Path
from work_instruction.weld_suggestions import analyze
from work_instruction.review_declarations import ReviewDeclarations
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('directory',type=Path);p.add_argument('output',type=Path);p.add_argument('declaration',type=Path)
    a=p.parse_args();analyze(a.directory,a.output,ReviewDeclarations.model_validate_json(a.declaration.read_bytes()))
