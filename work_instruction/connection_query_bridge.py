"""Build read-only pair queries from exact retained physical occurrences."""
from itertools import combinations
from hashlib import sha256
from .assembly_interfaces import ConnectionQuery


def scene_queries(scene, max_records=200000):
    ids=sorted(o.original.occurrence_id for o in scene.occurrences)
    if len(ids)!=len(set(ids)):
        raise ValueError('Scene has duplicate physical occurrence identities')
    if len(ids)<2:
        raise ValueError('Connection analysis requires at least two physical occurrences')
    if len(ids)*(len(ids)-1)//2>max_records:
        raise ValueError('Scene pair count exceeds the connection request budget; supply a bounded analysis scope')
    frame=scene.request.catalog.request.structure.request.world_frame_id
    return tuple(ConnectionQuery(query_id='pair:'+sha256((a+'\0'+b).encode()).hexdigest(),
        occurrence_a=a,occurrence_b=b,frame_id=frame) for a,b in combinations(ids,2))
