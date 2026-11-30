"""Read-only comparison of a failed scene registry with its original STEP."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
from cad_mating_analysis import _read_step_shapes
from universal_cad_interpreter import interpret_geometry
from work_instruction.contract_core import canonical_json_bytes


def differences(a, b, path=''):
    if canonical_json_bytes(a) == canonical_json_bytes(b):return []
    if isinstance(a, dict) and isinstance(b, dict):
        return [row for k in sorted(a.keys() | b.keys()) for row in differences(a.get(k), b.get(k), path+'/'+k)]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [row for i,(x,y) in enumerate(zip(a,b)) for row in differences(x,y,path+'/'+str(i))]
    return [{'path': path, 'saved': a, 'current': b, 'saved_type': type(a).__name__, 'current_type': type(b).__name__}]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    raw = json.loads((args.directory/'wi_scene.json').read_bytes())
    catalog = raw['request']['catalog']['request']
    originals = {p['id']:p['geometry'] for r in catalog['interpreter_reports'] for p in json.loads(r['report_json'])['parts']}
    content = (args.directory/'source.step').read_bytes()
    shapes = _read_step_shapes(content)
    output = []
    for record in raw['geometry']:
        if record['status'] == 'loaded':continue
        if sha256(content).hexdigest() != record['input_sha256']:raise ValueError('Changed source')
        key = record['interpreter_part_id']
        current = interpret_geometry(shapes[key], key)
        output.append({'part': key, 'saved_sha256': record['registry_sha256'],
            'current_sha256': sha256(canonical_json_bytes(current)).hexdigest(),
            'differences': differences(originals[key], current)})
    args.output.write_text(json.dumps(output, indent=2), encoding='utf-8')
    print(json.dumps([{'part': r['part'], 'difference_count': len(r['differences']),
        'same_hash': r['saved_sha256'] == r['current_sha256']} for r in output]), flush=True)
