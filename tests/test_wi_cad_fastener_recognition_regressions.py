"""Current cross-owner evidence bindings and shared-definition processing bounds."""
import pytest
pytest.importorskip('cadquery')
import cad_fastener_recognition as fasteners
import cad_metadata_pmi as metadata
import test_wi_cad_metadata_pmi as meta_samples
from test_wi_cad_fastener_recognition import prepared,identify


@pytest.mark.parametrize('count',[1,6])
def test_repeated_occurrences_assess_each_definition_once_per_derivation(tmp_path,monkeypatch,count):
    sample=prepared(tmp_path,count=count)
    original=fasteners._geometry
    calls=[]
    def counted(definition,tolerance):
        calls.append(definition.definition_id if definition else None)
        return original(definition,tolerance)
    monkeypatch.setattr(fasteners,'_geometry',counted)
    result=identify(sample).result
    assert len(result.fasteners.occurrences)==count and len(calls)==2 and calls[0]==calls[1]


@pytest.mark.parametrize('kind',['source','reference'])
def test_separately_supplied_metadata_cannot_contradict_current_catalogue_context(tmp_path,kind):
    request,fp,mp=prepared(tmp_path,descriptions={0:'bolt'},include_metadata=False)
    ctx=meta_samples.evidence_context(mp.result.request)
    catalogue=fp.result.request.catalog.request.current_context
    if kind=='source':
        source=next(s for s in catalogue.sources if s.source_id=='bom')
        ctx=ctx.validated_replace(sources=(*ctx.sources,source.validated_replace(revision='old')))
    else:
        ref=next(r for r in catalogue.dependencies if r.record_id=='geometry-map')
        ctx=ctx.validated_replace(dependencies=(*ctx.dependencies,ref.validated_replace(revision='old')))
    changed=metadata.build_cad_metadata(mp.result.request.validated_replace(current_context=ctx),mp.source)
    with pytest.raises(ValueError,match='Contradictory catalogue/metadata'):
        request.validated_replace(metadata=changed.result)


def test_stale_owner_policy_code_fails_handoff(tmp_path):
    request,fp,mp=prepared(tmp_path)
    with pytest.raises(ValueError,match='policy code'):
        identify((request.validated_replace(owner_sha256='0'*64),fp,mp))
