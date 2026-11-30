"""Standalone computational search defaults; never physical motion clearance."""
from copy import deepcopy
from hashlib import sha256
import math
from .assembly_contracts import VersionedRecord
from .contract_core import canonical_json_bytes

class SearchPolicy(VersionedRecord):
    source_report_sha256: str
    basis: str
    generated: dict
    original_settings: dict
    authority: str='computational_exploration_only_not_physical_clearance_or_approval'

def with_search_defaults(inputs, cad):
    result=deepcopy(inputs)
    original=result.get('settings',{})
    request=deepcopy(original)
    present={item['key'] for item in request.get('overrides',[])}
    missing={'search.travel_bound','search.time_budget'}-present
    if not missing:return result,None
    boxes=[item.get('bounds_world_mm') for item in cad.get('instances',[])]
    good=bool(boxes) and cad.get('units',{}).get('length')=='mm'
    good=good and all(b and len(b.get('min',[]))==3 and len(b.get('max',[]))==3 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in (*b['min'],*b['max'])) and all(a<=z for a,z in zip(b['min'],b['max'])) for b in boxes)
    distance=1000.0;basis='Fallback computational exploration cap of 1000 mm; CAD world bounds unavailable'
    if good:
        size=[max(b['max'][i] for b in boxes)-min(b['min'][i] for b in boxes) for i in range(3)]
        distance=max(1.0,2*math.hypot(*size));basis='Twice the diagonal of the union of retained CAD world bounding boxes, minimum 1 mm'
    generated={}
    if 'search.travel_bound' in missing:generated['search.travel_bound']={'state':'set','value':{'value':distance,'unit':'mm','quantity_kind':'length'}}
    if 'search.time_budget' in missing:generated['search.time_budget']={'state':'set','value':{'value':30,'unit':'s','quantity_kind':'duration'}}
    digest=sha256(canonical_json_bytes(cad)).hexdigest()
    policy=SearchPolicy(record_id='standalone-search-policy:'+digest,revision=sha256(canonical_json_bytes({'original':original,'generated':generated})).hexdigest(),source_report_sha256=digest,basis=basis,generated=generated,original_settings=original)
    request['project_source']=policy.as_reference().model_dump(mode='json')
    request['overrides']=[*request.get('overrides',[]),*({'key':key,'selection':value} for key,value in generated.items())]
    if 'consumers' not in request:
        from typing import get_args
        from .planning_settings import ConsumerId
        request['consumers']=[{'consumer_id':key} for key in get_args(ConsumerId)]
    result['settings']=request
    return result,policy
