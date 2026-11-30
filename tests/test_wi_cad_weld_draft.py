from types import SimpleNamespace
import pytest
from work_instruction.cad_weld_draft import build_steps, edit_suggestions
from work_instruction.weld_suggestions import WeldSuggestion, suggestions_from_pairs


def joint(**changes):
    return WeldSuggestion(joint_id='W-1',occurrence_ids=('a','b'),part_names=('Leg','Rail'),
        face_pairs=(('face-a','face-b'),),query_id='q1',size_mm=6.35,**changes)


def test_contact_candidates_exclude_intersections_and_distant_faces():
    def pair(status,relations):
        return SimpleNamespace(status=status,occurrence_ids=('a','b'),
            observations=[SimpleNamespace(face_ids=('fa','fb'),relations=relations)])
    results=suggestions_from_pairs([pair('intersecting',['boundary_proximity']),
        pair('assessed',['surface_distance']),pair('assessed',['boundary_proximity'])],
        {'a':'Leg','b':'Rail'},{frozenset(('a','b')):'q1'},6.35)
    assert len(results)==1 and results[0].face_pairs==( ('fa','fb'), )
    assert results[0].disposition=='proposed' and results[0].length_mm is None


def test_welds_follow_both_members_and_rejection_is_respected():
    proposal=SimpleNamespace(request=SimpleNamespace(model=SimpleNamespace(occurrence_ids=lambda:{'a','b'})))
    base=[dict(unit_id=o,parts=[o],part_names=[o],tooling='',support='',safety='') for o in ('a','b')]
    result=build_steps(proposal,SimpleNamespace(joints=[joint()]),base)
    assert [s['kind'] for s in result]==['position','position','join']
    assert result[-1]['depends_on']==['position:a','position:b']
    assert all(s['tooling']==s['support']==s['safety']=='' for s in result)
    assert len(build_steps(proposal,SimpleNamespace(joints=[joint(disposition='rejected')]),base))==2
    with pytest.raises(ValueError,match='different assembly'):
        build_steps(SimpleNamespace(request=SimpleNamespace(model=SimpleNamespace(occurrence_ids=lambda:{'a'}))),SimpleNamespace(joints=[joint()]),base)


def test_edit_protects_sources_and_handles_stale_duplicate_missing_rows():
    class Current:
        revision='1'
        joints=(joint(),)
        def validated_replace(self,**kwargs):return SimpleNamespace(**kwargs)
    current=Current()
    payload={'revision':'1','joints':[{'joint_id':'W-1','size_mm':7,'length_mm':25,'side':'Outside','notes':'Review'}]}
    edited=edit_suggestions(current,payload)
    assert edited.joints[0].size_mm==7 and edited.joints[0].face_pairs==current.joints[0].face_pairs
    assert edited.joints[0].disposition=='edited'
    for bad in [dict(payload,revision='old'),dict(payload,joints=[]),dict(payload,joints=payload['joints']*2),
        dict(payload,joints=[dict(payload['joints'][0],occurrence_ids=['evil','b'])])]:
        with pytest.raises(ValueError):edit_suggestions(current,bad)


@pytest.mark.parametrize('value',[0,-1,float('nan'),float('inf')])
def test_invalid_sizes_rejected(value):
    with pytest.raises(ValueError):joint().validated_replace(size_mm=value)
