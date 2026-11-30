"""Local UI control fixture: slow checkpointed worker, no engineering claims."""
import sys,json,time
from pathlib import Path
from io import BytesIO
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from work_instruction import standalone as app
from work_instruction import import_progress
root=Path(__file__).resolve().parents[1]
active=json.loads((root/'docs/conveyor_factory_acceptance/active-run.json').read_text(encoding='utf-8'));source=Path(active['directory'])
def interpret(path,*,progress):
    for index in range(1200):
        progress('QA component '+str(index),index,1200);time.sleep(.05)
    return app.read_json(source/'cad-interpretation.json')
import_progress.interpret_with_progress=interpret
store=app.Store(root/'outputs/process-controls-qa'/uuid.uuid4().hex)
content=(source/'source.step').read_bytes();store.create('Control QA conveyor.step',BytesIO(content),len(content))
server=app.Server(('127.0.0.1',8793),store)
print('READY http://127.0.0.1:8793',flush=True)
try:server.serve_forever()
finally:
    for control in store.controls.values():
        if not control.finished and not control.stopped:control.command('stop')
    server.server_close();store.executor.shutdown(wait=True)
