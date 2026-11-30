"""Export Programs 31-34 and verify explicit cold owner reloads."""
from pathlib import Path
import hashlib
import json
import sys
import warnings
from pydantic.json_schema import PydanticJsonSchemaWarning
warnings.filterwarnings('error',category=PydanticJsonSchemaWarning)
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests')]
from work_instruction import manual_assembly_worksheet as worksheet, manual_assembly_graph as graph
from work_instruction import manual_assembly_adapter as adapter, action_motion_bridge as motion
import test_wi_manual_programs as manual
import test_wi_action_motion_bridge as diagnostic


def write(path,value):
    target=ROOT/path;target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def export():
    snap=manual.snapshot();draft=worksheet.EditorDraft(base_snapshot=snap,document=worksheet.document(snap),author='synthetic-editor',new_revision='2')
    gr=manual.request();gr_result=graph.validate_graph(gr)
    ar=adapter.ManualRecipeRequest(record_id='manual-recipe',revision='1',graph=gr_result,owner_sha256=adapter.owner_stamp())
    mr=diagnostic.request()
    entries=((worksheet,'manual-worksheet-editor','MANUAL_ASSEMBLY_WORKSHEET',draft,worksheet.import_draft(draft)),
        (graph,'manual-assembly-graph','MANUAL_ASSEMBLY_GRAPH_VALIDATOR',gr,gr_result),
        (adapter,'manual-worksheet-recipe','MANUAL_WORKSHEET_TO_RECIPE',ar,adapter.convert_recipe(ar)),
        (motion,'standalone-motion-study','STANDALONE_MOTION_STUDY',mr,motion.study_motion(mr)))
    for module,slug,doc,request,result in entries:
        schemas=[];examples=[]
        for kind,value in (('request',request),('result',result)):
            schema=f'schemas/work_instruction/{slug}-{kind}.v1.schema.json';example=f'examples/work_instruction/{slug}-{kind}.v1.json'
            reserved=json.loads((ROOT/'docs/MANUAL_WORKSHEET_EDIT_SERVICE_INDEX.json').read_text())
            assert schema not in {entry['path'] for entry in reserved['schemas']}, 'Editor artifacts must not replace the existing service contracts'
            assert type(value).model_validate_json(value.model_dump_json())==value
            write(schema,type(value).model_json_schema());write(example,value.model_dump(mode='json'))
            schemas.append(dict(class_name=type(value).__name__,path=schema));examples.append(dict(class_name=type(value).__name__,path=example,purpose='Synthetic offline sample, not engineering qualification'))
        files=[Path(module.__file__)]
        if module is worksheet: files.extend(ROOT/'work_instruction'/('manual_assembly_worksheet.'+ext) for ext in ('html','css','js'))
        write(f'docs/{doc}_INDEX.json',dict(mindmap_bubble=getattr(module,'OWNER_ID','wi_manual_editor'),implementation=Path(module.__file__).relative_to(ROOT).as_posix(),
            implementation_sha256=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),
            sources={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
            documentation=f'docs/{doc}.txt',schemas=schemas,examples=examples,
            saved_result_lifecycle='Explicit source/graph/converter/diagnostic owner reload; exact current inputs and source hashes; no downstream domain replay'))
        print(slug+': exported and round-tripped',flush=True)
    write('examples/work_instruction/manual-worksheet-snapshot.v1.json',snap.model_dump(mode='json'))
    write('schemas/work_instruction/manual-worksheet-document.v1.schema.json',worksheet.WorksheetDocument.model_json_schema())
    write('examples/work_instruction/manual-worksheet-document.v1.json',worksheet.document(snap).model_dump(mode='json'))
    # Native manual request is portable at execute(), with the existing service
    # enforcing real source-file preflight separately for its CLI.
    from work_instruction import manual_assembly_service as service
    command=service.ManualRequest(record_id='compile',revision='1',operation='compile',snapshot=snap,expected_snapshot=snap.as_reference())
    write('examples/work_instruction/manual-worksheet-compile.v1.json',command.model_dump(mode='json'))
    native=service.execute(command,services=adapter.services())
    assert native.outcome=='succeeded'
    service_index=json.loads((ROOT/'docs/MANUAL_WORKSHEET_EDIT_SERVICE_INDEX.json').read_text())
    for entry in service_index['schemas']:
        write(entry['path'],getattr(service,entry['class_name']).model_json_schema())
    # These names belong to the existing service schema family, not the editor.
    for kind,value in (('request',command),('result',native)):
        example=f'examples/work_instruction/manual-worksheet-{kind}.v1.json'
        write(example,value.model_dump(mode='json'))
        service_index['examples']=[entry for entry in service_index['examples'] if entry['path']!=example]
        service_index['examples'].append(dict(class_name=type(value).__name__,path=example,purpose='Synthetic native graph/converter integration; no physical approval'))
    write('docs/MANUAL_WORKSHEET_EDIT_SERVICE_INDEX.json',service_index)


def cold_check():
    read=lambda slug,kind:(ROOT/f'examples/work_instruction/{slug}-{kind}.v1.json').read_text(encoding='utf-8')
    draft=worksheet.EditorDraft.model_validate_json(read('manual-worksheet-editor','request'))
    assert worksheet.import_draft(draft)==worksheet.WorksheetSnapshot.model_validate_json(read('manual-worksheet-editor','result'))
    gr=graph.GraphRequest.model_validate_json(read('manual-assembly-graph','request'))
    graph.reload_graph(read('manual-assembly-graph','result'),gr)
    # Explicit upstream source-owner reload precedes parsing the standalone
    # journal, whose catalogue uses the earlier programs' verified owner cache.
    diagnostic.request()
    def forbidden(*args,**kwargs): raise AssertionError('Downstream domain replay is prohibited')
    graph.validate_graph=forbidden
    diagnostic.source.source.actions.geometry.generate_geometry_actions=forbidden
    diagnostic.source.source.actions.joining.validator.validate_joining=forbidden
    ar=adapter.ManualRecipeRequest.model_validate_json(read('manual-worksheet-recipe','request'))
    saved=adapter.reload_recipe(read('manual-worksheet-recipe','result'),ar)
    assert adapter.verified_recipe(saved)==saved
    mr=motion.StudyRequest.model_validate_json(read('standalone-motion-study','request'))
    result=motion.reload_study(read('standalone-motion-study','result'),mr)
    motion.engine.evaluate_motion=forbidden;motion.support.check_support=forbidden
    assert motion.verified_study(result,mr)==result
    for doc in ('MANUAL_ASSEMBLY_WORKSHEET','MANUAL_ASSEMBLY_GRAPH_VALIDATOR','MANUAL_WORKSHEET_TO_RECIPE','STANDALONE_MOTION_STUDY'):
        index=json.loads((ROOT/f'docs/{doc}_INDEX.json').read_text())
        for name,expected in index['sources'].items():assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==expected
    print('Eight saved request/result examples passed cold owner reload and exact reuse; indexes current',flush=True)


if __name__=='__main__': cold_check() if '--cold-check' in sys.argv else export()
