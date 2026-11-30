"""Local two-screen host for CAD intake and the native authored instruction pipeline.

No model calls, inferred engineering sequence, or production release. Immutable
CAD copies and authored revisions keep the real owner handoffs reviewable.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import threading
from typing import Literal
from urllib.parse import unquote, urlsplit
import uuid
import webbrowser

from pydantic import Field, StrictBool
from .contract_core import ContractModel, Text, canonical_json_bytes
from .assembly_contracts import (ActionCondition, AssemblyAction, ContractContext,
    FrameDefinition, IllustrationManifest, InputSnapshot, InstructionStep,
    Occurrence, OccurrenceMapping, OccurrenceUse, RigidPose, SourceBinding,
    SourceRecord, StepActionUse, VersionedRecord)
from .run_control import ACTIVE, RunControl, RunStopped
from . import manual_assembly_worksheet as worksheet
from . import manual_assembly_graph as graph
from . import manual_assembly_adapter as adapter
from . import generate as renderer
from .cad_instruction_output import CATEGORIES, ContentDeclaration
from .cad_instruction_illustrations import AssetDeclaration
from .manual_assembly_service import WorksheetSnapshot

ROOT = Path(__file__).resolve().parents[1]
ASSETS = Path(__file__).with_name('standalone_assets')
MAX_UPLOAD = 512 * 1024 * 1024
ARTIFACTS = {'cad-interpretation.json', 'source.step', 'worksheet.json', 'graph.json',
             'recipe.json', 'render-result.json', 'instructions.html', 'instructions.json', 'authoring.json', 'manual-service.json', 'wi_plan-request.json', 'wi_plan.json',
             'workflow-status.json', 'workflow-inputs.json', 'workflow-input-schemas.json', 'manual-illustrations.json'}


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, value):
    if hasattr(value, 'model_dump'):
        value = value.model_dump(mode='json')
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    os.replace(temporary, path)


@contextmanager
def data_lock(root):
    """OS-held lock releases on a crash; another launcher cannot recover live jobs."""
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root/'.app.lock').open('a+b') as stream:
        if stream.tell()==0:
            stream.write(b'0'); stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('This saved-run directory is already open in another app. Use that window or a different --data-dir.') from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name=='nt': msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class ContentInput(ContractModel):
    disposition: Literal['supplied', 'not_required', 'missing'] = 'missing'
    text: str = Field(default='', max_length=10000)


class StepInput(ContractModel):
    title: Text
    kind: Literal['position', 'insert', 'fasten', 'tighten', 'join', 'inspect', 'transfer',
                  'reorient', 'hold', 'release', 'readiness_check', 'remove', 'wait']
    occurrences: tuple[OccurrenceUse, ...]
    method: Text
    tools: ContentInput
    settings: ContentInput
    safety: ContentInput
    acceptance: ContentInput
    readiness: ContentInput


class Authoring(VersionedRecord):
    title: Text
    author: Text
    scope: Text
    source_notes: Text
    scope_occurrence_ids: tuple[str, ...]
    steps: tuple[StepInput, ...] = Field(min_length=1, max_length=500)
    confirm_authored_order: StrictBool
    text_only: StrictBool


def build_inputs(cad, source_path, authoring_path, form):
    """Adapt actual interpreter instances; never multiply BOM quantities."""
    digest = sha256(source_path.read_bytes()).hexdigest()
    if cad['source']['sha256'] != digest:
        raise ValueError('CAD bytes changed since import. Import a new run.')
    cad_source = SourceRecord(source_id='cad', revision=digest, kind='cad', declared_format='STEP',
        location=str(source_path), availability='available', content_sha256=digest, declared_unit='mm',
        issue='CAD-only input: BOM reconciliation, native mates and engineering specifications are not supplied.')
    authored = SourceRecord(source_id='authoring', revision=form.revision, kind='manual_worksheet',
        declared_format='standalone-authoring/1', location=str(authoring_path), availability='available',
        content_sha256=sha256(authoring_path.read_bytes()).hexdigest())
    occurrences, frames, mappings = [], [FrameDefinition(frame_id='world')], []
    parts = {p['id']: p for p in cad['parts']}
    for index, item in enumerate(cad['instances']):
        frame = f'occurrence-frame-{index+1}'
        pose = RigidPose(parent_frame_id='world', child_frame_id=frame,
                         matrix=tuple(v for row in item['placement_world'] for v in row))
        frames.append(FrameDefinition(frame_id=frame, parent_frame_id='world', placement=pose))
        part = parts[item['part_id']]
        issues = tuple(str(i) for i in part['geometry'].get('issues', []))
        if part['geometry'].get('status') != 'measured':
            issues += ('Source geometry requires review.',)
        occurrences.append(Occurrence(occurrence_id=item['id'], definition_id=item['part_id'], source_id='cad',
            geometry_reference='cad-interpretation.json#'+item['part_id'], placement=pose, issues=issues))
        mappings.append(OccurrenceMapping(mapping_id=f'cad-only-{index+1}', status='cad_only',
            occurrence_id=item['id'], bom_row_ids=(), source_bindings=(SourceBinding(source_id='cad',
            revision=digest, content_sha256=digest),), issue='No BOM row matched; CAD occurrence only.'))
    return InputSnapshot(sources=(cad_source, authored), occurrences=tuple(occurrences), mappings=tuple(mappings)), tuple(frames)


def compile_authored(cad, source_path, directory, form):
    """Capture the authored worksheet, then enter the existing unified workflow."""
    form = Authoring.model_validate(form)
    if not form.confirm_authored_order or not form.text_only:
        raise ValueError('Confirm the authored order and text-only draft scope before generation.')
    if len(set(form.scope_occurrence_ids)) != len(form.scope_occurrence_ids):
        raise ValueError('Duplicate scope occurrences.')
    authoring_path = directory / 'authoring.json'
    write_json(authoring_path, form)
    inputs, frames = build_inputs(cad, source_path, authoring_path, form)
    available = {o.occurrence_id for o in inputs.occurrences}
    if not form.scope_occurrence_ids or not set(form.scope_occurrence_ids) <= available:
        raise ValueError('Choose a nonempty scope from this CAD run.')
    evidence = form.as_reference()
    names = {i['id']: i['name'] for i in cad['instances']}
    boxes = [worksheet.WorksheetBox(box_id='part-'+str(i), kind='part', label=names[key], occurrence_id=key)
             for i, key in enumerate(form.scope_occurrence_ids)]
    steps, links, declarations = [], [], []
    for index, item in enumerate(form.steps):
        if not item.occurrences:
            raise ValueError(f'Step {index+1}: choose at least one physical occurrence.')
        action_id = f'action-{index+1}'
        def condition(category):
            value = getattr(item, category)
            if value.disposition != 'supplied' or not value.text.strip():
                return ()
            return (ActionCondition(condition_id=action_id+':'+category, description=value.text,
                required_for='execution', status='supplied', evidence=(evidence,)),)
        action = AssemblyAction(record_id=action_id, revision=form.revision, kind=item.kind,
            occurrences=item.occurrences, depends_on=(f'action-{index}',) if index else (), method=item.method,
            tools=(evidence,) if item.tools.disposition == 'supplied' else (),
            safety_requirements=(evidence,) if item.safety.disposition == 'supplied' else (),
            preconditions=condition('readiness'), completion_conditions=condition('acceptance'),
            authored_by=form.author, provenance='authored', evidence=(evidence,))
        boxes.append(worksheet.WorksheetBox(box_id=action_id, kind='operation', label=item.title, action=action))
        if index:
            links.append(worksheet.WorksheetLink(link_id=f'order-{index}', kind='prerequisite',
                source_box=f'action-{index}', target_box=action_id, evidence=(evidence,)))
        part_labels = ', '.join(names.get(o.occurrence_id, o.occurrence_id)+' ['+o.role+']' for o in item.occurrences)
        steps.append(InstructionStep(step_id=f'step-{index+1}', title=item.title,
            text='Selected CAD parts: '+part_labels+'\n\n'+item.method,
            wording_provenance='template', actions=(StepActionUse(action_id=action_id, segment=1),)))
        for category in CATEGORIES:
            value = ContentInput(disposition='supplied', text=item.method) if category == 'method' else getattr(item, category)
            disposition = value.disposition if value.text.strip() else 'missing'
            declarations.append(ContentDeclaration(record_id=action_id+':'+category, revision=form.revision,
                action=action.as_reference(), category=category, disposition=disposition,
                text=value.text.strip() or 'Not supplied by author.', evidence=(evidence,), author=form.author))
    excluded = len(available-set(form.scope_occurrence_ids))
    doc = worksheet.WorksheetDocument(boxes=tuple(boxes), links=tuple(links), frames=frames,
        steps=tuple(steps), declarations=tuple(declarations), scope_occurrence_ids=form.scope_occurrence_ids,
        scope_description=form.scope, notes=f'{form.source_notes}\n{excluded} CAD occurrences excluded from authored scope. '
        'No automated assembly sequence, collision, stability, joining, tooling or whole-plan validation. '
        'Settings are authored text, not verified engineering calculations. Text-only output; CAD illustrations are not supplied.')
    snapshot = WorksheetSnapshot(record_id=form.record_id+':worksheet', revision=form.revision,
        assembly_id=source_path.parent.name, assembly_revision=inputs.sources[0].revision,
        inputs=inputs, graph_schema=worksheet.SCHEMA,
        graph_json=canonical_json_bytes(doc.model_dump(mode='json')).decode(), authored_by=form.author)
    write_json(directory/'worksheet.json', snapshot)
    from .authored_workflow import generate_snapshot
    return generate_snapshot(snapshot, doc, directory, form.title)


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.controls = {}
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cad-worker')
        for path in self.root.glob('*/job.json'):
            job = read_json(path)
            changed = False
            if job['status'] in ACTIVE:
                job.update(status='interrupted', message='App stopped during import. Import the CAD again.')
                changed = True
            for revision in job.get('revisions', []):
                if revision.get('mode')=='native' and revision['status'] in ACTIVE:
                    revision.update(status='interrupted', issues=['App stopped during planning. Run a new revision; the partial evidence is retained.'])
                    changed = True
            if changed:
                write_json(path, job)

    def folder(self, key):
        if not re.fullmatch(r'[a-f0-9]{32}', key):
            raise ValueError('Invalid run ID.')
        path = self.root/key
        if not path.is_dir():
            raise FileNotFoundError('Run not found.')
        return path

    def get(self, key):
        with self.lock:
            return read_json(self.folder(key)/'job.json')

    def weld_candidates(self, key, revision_id, answers=None):
        """Edit only source-bound weld suggestions, without restarting CAD."""
        from .weld_suggestions import WeldSuggestions
        from .cad_weld_draft import edit_suggestions, publish
        with self.lock:
            job = self.get(key)
            revision = next((r for r in job['revisions'] if r['id']==revision_id), None)
            if revision is None:raise FileNotFoundError('Unknown revision.')
            folder = self.folder(key)/revision_id/'cad-proposed-pipeline'
            candidate_path = folder/'weld-suggestions.json'
            current = WeldSuggestions.model_validate_json(candidate_path.read_bytes())
            if answers is not None:
                if revision['status'] in ACTIVE:raise ValueError('Wait for the active stage before editing the saved draft.')
                revised = edit_suggestions(current, answers)
                # Preserve the old immutable candidate revision for traceability.
                archive=folder/'joint-history';archive.mkdir(exist_ok=True)
                history=archive/(sha256(current.model_dump_json().encode()).hexdigest()+'.json')
                if not history.exists():history.write_text(current.model_dump_json(indent=2),encoding='utf-8')
                result=publish(folder,revised)
                for name in ('instructions.html','instructions.json'):
                    target=self.folder(key)/revision_id/name
                    temporary=target.with_suffix(target.suffix+'.tmp')
                    temporary.write_bytes((folder/name).read_bytes());os.replace(temporary,target)
                current=revised
                revision['step_count']=len(result['steps'])
                write_json(self.folder(key)/'job.json',job)
            return {'revision':current.revision,'joints':[j.model_dump(mode='json') for j in current.joints],
                    'physical_approval':False}

    def update(self, key, **changes):
        with self.lock:
            job = self.get(key)
            job.update(changes)
            write_json(self.folder(key)/'job.json', job)

    def jobs(self):
        with self.lock:
            return sorted((read_json(p) for p in self.root.glob('*/job.json')), key=lambda j:j['created'], reverse=True)

    def create(self, filename, stream, length):
        if Path(filename).suffix.lower() not in {'.step','.stp'}:
            raise ValueError('Native Creo .asm/.prt is not supported. Export a STEP (.step or .stp) assembly in Creo.')
        if not 0 < length <= MAX_UPLOAD:
            raise ValueError('Choose a nonempty STEP file up to 512 MB.')
        with self.lock:
            if any(j['status'] in ACTIVE for j in self.jobs()):
                raise ValueError('A CAD import is already running. Wait for it to finish.')
            key = uuid.uuid4().hex
            directory = self.root/key
            directory.mkdir()
            job = {'id':key, 'name':Path(filename).name, 'created':datetime.now(timezone.utc).isoformat(),
                   'status':'uploading', 'message':'Saving source', 'revisions':[]}
            write_json(directory/'job.json', job)
            try:
                with (directory/'source.step').open('xb') as output:
                    remaining = length
                    while remaining:
                        chunk = stream.read(min(1024*1024, remaining))
                        if not chunk: raise ValueError('Upload interrupted before all source bytes arrived.')
                        output.write(chunk)
                        remaining -= len(chunk)
                self.update(key, status='queued', message='Waiting for CAD interpretation')
            except Exception as exc:
                self.update(key, status='failed', message=str(exc))
                raise
            self.new_control(key)
            self.executor.submit(self.import_cad, key)
            return self.get(key)

    def new_control(self, key, revision=None):
        def notify(status):
            if revision:self.revise(key,revision,status=status,waiting_owner=control.waiting_owner)
            else:self.update(key,status=status,message={'pause_requested':'Pause requested; waiting for the current native operation.','paused':'Paused. Resume to continue.','stopping':'Stop requested; waiting for the current native operation.','running':'Resuming process.'}[status])
        control=RunControl(notify);self.controls[(key,revision)]=control
        return control

    def control_process(self, key, revision, action):
        job=self.get(key)
        if revision:
            row=next((r for r in job['revisions'] if r['id']==revision and r.get('mode')=='native'),None)
            if row is None:raise ValueError('Native revision does not belong to this assembly.')
        else:row=job
        if action=='rerun':
            if row['status'] in ACTIVE:raise ValueError('Stop or finish this process before rerunning it.')
            if revision:return self.start_workflow(key,self.workflow_inputs(key,revision))
            with (self.folder(key)/'source.step').open('rb') as stream:
                return self.create(job['name'],stream,(self.folder(key)/'source.step').stat().st_size)
        control=self.controls.get((key,revision))
        if control is None or row['status'] not in ACTIVE:raise ValueError('No live controllable process for this selection.')
        control.command(action)
        return {'status':action,'job_id':key,'revision_id':revision}

    def import_cad(self, key):
        control=self.controls.get((key,None)) or self.new_control(key)
        try:
            control.checkpoint()
            self.update(key,status='running',message='Reading STEP assembly and recognizing geometry.',progress_percent=0,current_program='universal_cad_interpreter.interpret_cad')
            from .import_progress import interpret_with_progress
            def progress(label,completed,total):
                control.checkpoint()
                self.update(key,progress_percent=min(95,int(95*completed/max(total,1))),current_program='universal_cad_interpreter.interpret_cad',message=label)
            cad = interpret_with_progress(self.folder(key)/'source.step',progress=progress)
            control.checkpoint()
            def publish():
                write_json(self.folder(key)/'cad-interpretation.json', cad)
                self.update(key, status='ready', message='CAD imported. Run the planning workflow or author a manual draft.',progress_percent=100,current_program=None,
                    summary=cad['summary'], geometry_status=cad['status'], source_sha256=cad['source']['sha256'],
                    cad_report_sha256=sha256((self.folder(key)/'cad-interpretation.json').read_bytes()).hexdigest())
            control.finish(publish)
        except RunStopped:
            self.update(key,status='stopped',current_program=None,message='Import stopped. Rerun creates a fresh import from the saved source.')
        except Exception as exc:
            self.update(key, status='failed',current_program=None,message=f'{type(exc).__name__}: {exc}')
        finally:
            with control.condition:control.finished=True

    def detail(self, key):
        job = self.get(key)
        if job['status']=='ready':
            cad = read_json(self.folder(key)/'cad-interpretation.json')
            parts = {p['id']:p for p in cad['parts']}
            job['instances'] = [{**i, 'geometry_status':parts[i['part_id']]['geometry']['status']}
                                for i in cad['instances']]
            job['limitations'] = cad['limitations']
        return job

    def generate(self, key, data):
        with self.lock:
            if self.get(key)['status']!='ready': raise ValueError('Import must finish before generating instructions.')
            directory = self.folder(key)
            if self.get(key).get('cad_report_sha256') != sha256((directory/'cad-interpretation.json').read_bytes()).hexdigest():
                raise ValueError('Saved CAD report changed or lacks its import receipt. Import a new run.')
            revision = uuid.uuid4().hex
            form = Authoring.model_validate({**data, 'record_id':'authoring-'+key, 'revision':revision})
            target = directory/revision
            target.mkdir()
            try:
                result = compile_authored(read_json(directory/'cad-interpretation.json'), directory/'source.step', target, form)
            except (ValueError, KeyError) as exc:
                result = {'status':'blocked', 'profile':'diagnostic', 'issues':[str(exc)]}
            result.update(id=revision, title=form.title, created=datetime.now(timezone.utc).isoformat())
            job = self.get(key)
            self.update(key, revisions=[*job['revisions'], result])
            return result

    def capture_bom(self, key, filename, stream, length):
        """Capture an immutable supporting source; filenames never choose paths."""
        suffix=Path(filename).suffix.lower()
        if suffix not in {'.csv','.tsv','.xlsx','.json'}:
            raise ValueError('BOM uploads support CSV, TSV, XLSX or JSON.')
        if not 0 < length <= 32*1024*1024: raise ValueError('Choose a BOM up to 32 MB.')
        with self.lock:
            job=self.get(key)
            if job['status']!='ready': raise ValueError('Finish the CAD import first.')
            identity=uuid.uuid4().hex
            directory=self.folder(key)/'supporting'/identity
            directory.mkdir(parents=True)
            path=directory/('bom'+suffix)
            digest=sha256()
            with path.open('xb') as output:
                remaining=length
                while remaining:
                    chunk=stream.read(min(1024*1024,remaining))
                    if not chunk: raise ValueError('BOM upload interrupted.')
                    output.write(chunk);digest.update(chunk);remaining-=len(chunk)
            record={'id':identity,'name':Path(filename).name,'filename':path.name,'sha256':digest.hexdigest()}
            self.update(key,bom_uploads=[*job.get('bom_uploads',[]),record])
            return record

    def revise(self, key, revision_id, **changes):
        with self.lock:
            job=self.get(key)
            rows=[{**r,**changes} if r['id']==revision_id else r for r in job['revisions']]
            self.update(key,revisions=rows)

    def workflow_inputs(self, key, revision):
        """Return editable inputs, retaining captured BOM identity rather than a path."""
        with self.lock:
            job = self.get(key)
            row = next((r for r in job['revisions'] if r['id'] == revision and r.get('mode') == 'native'), None)
            if row is None:
                raise FileNotFoundError('Native revision not found for this assembly.')
            target = self.folder(key)/revision
            source = target/row.get('answer_file','workflow-inputs.json')
            expected=row.get('answer_sha256') or row.get('inputs_sha256')
            if expected and sha256(source.read_bytes()).hexdigest() != expected:
                raise ValueError('Saved workflow inputs changed; use the original engineering input package.')
            inputs = read_json(source)
            bom = inputs.get('bom', {})
            captured_path = bom.pop('path', None)
            upload_id = row.get('bom_upload_id')
            if captured_path:
                captured = Path(captured_path)
                if captured.parent.resolve() != target.resolve() or captured.name not in {'bom.csv', 'bom.tsv', 'bom.xlsx', 'bom.json'}:
                    raise ValueError('Saved BOM does not belong to this revision.')
                digest = sha256(captured.read_bytes()).hexdigest()
                # Older revisions lack upload IDs. Match only their captured bytes
                # to a source in this assembly, never infer BOM identity by name.
                matches = [u for u in job.get('bom_uploads', [])
                           if u['sha256'] == digest and u['filename'] == captured.name
                           and (upload_id is None or u['id'] == upload_id)]
                if not matches:
                    raise ValueError('Captured BOM changed or its upload is unavailable; upload the matching BOM again.')
                upload = matches[0]
                original = self.folder(key)/'supporting'/upload['id']/upload['filename']
                if sha256(original.read_bytes()).hexdigest() != digest:
                    raise ValueError('Captured BOM upload changed; upload the matching BOM again.')
                upload_id = upload['id']
            elif upload_id:
                raise ValueError('Saved revision is missing its captured BOM path.')
            return {'inputs': inputs, 'bom_upload_id': upload_id, 'parent_revision_id': revision}

    def workflow_questions(self, key, revision):
        """Expose current native questions and input gaps without inventing answers."""
        row=next((r for r in self.get(key)['revisions'] if r['id']==revision),None)
        if row is None or row.get('mode')!='native':
            raise ValueError('Native revision does not belong to this assembly.')
        directory=self.folder(key)/revision
        report=read_json(directory/'workflow-status.json') if (directory/'workflow-status.json').is_file() else row
        questions=[]
        for exchange in report.get('information',[]):
            if exchange.get('state')=='open':
                question=exchange['question']
                questions.append({'id':question['question_id'],'owner':question['requesting_owner'],
                    'question':question['question'],'details':[question['acceptance_basis']],
                    'native_question':question})
        latest={s['owner']:s for s in report.get('stages',[])}
        if row.get('status')=='waiting_for_input':
            latest={k:v for k,v in latest.items() if k==row.get('waiting_owner')}
        for owner,stage in latest.items():
            if stage.get('status')!='needs_information' and stage.get('native_status')!='needs_information':continue
            if owner in {'wi_plan','wi_cad_entry'}:continue
            details=stage.get('missing') or stage.get('issues') or ['See the original stage report for unresolved inputs.']
            details=[i if isinstance(i,str) else (i.get('field','')+': '+i.get('message',str(i))) for i in details]
            # Scene's generic coordinator finding must retain the actionable native gaps.
            if owner=='wi_scene' and (directory/'wi_scene.json').is_file():
                scene=read_json(directory/'wi_scene.json')
                details=list(dict.fromkeys(i for a in scene.get('availability',[]) for i in a.get('issues',[]))) or details
            questions.append({'id':'missing:'+owner,'owner':owner,
                'question':'Please supply the missing information for this stage.', 'details':details})
        return {'job_id':key,'revision_id':revision,'status':row['status'],'questions':questions,
            'can_revise':row['status'] not in ACTIVE,'release_authorized':False}

    def submit_answers(self,key,revision,data):
        """Persist scoped answers and wake the same live stage, never enqueue a run."""
        control=self.controls.get((key,revision))
        if control is None:raise ValueError('This run has no live stage to resume. Use Rerun explicitly to start it again.')
        with control.condition:
            if not control.waiting_owner or control.finished or control.stopped or control.answers is not None:
                raise ValueError('This run is not waiting for answers. No new run was started.')
            if not isinstance(data,dict) or set(data)!={'inputs'} or not isinstance(data['inputs'],dict):
                raise ValueError('Supply the answers for the waiting stage.')
            package=self.workflow_inputs(key,revision)
            inputs=json.loads(json.dumps(data['inputs'],allow_nan=False))
            previous=package['inputs'];owner=control.waiting_owner
            # Changing completed inputs would invalidate retained work. Require an explicit rerun instead.
            def without_waiting(value):
                result=json.loads(json.dumps(value));owners=result.get('owners',{})
                owners.pop(owner,None)
                if not owners:result.pop('owners',None)
                return result
            if without_waiting(inputs)!=without_waiting(previous):
                raise ValueError('Only answers for '+owner+' can change while resuming. Use Rerun for changes to completed stages.')
            if inputs==previous:raise ValueError('No changed answers were supplied.')
            supplied=inputs.get('owners',{}).get(owner)
            if not isinstance(supplied,dict) or not isinstance(supplied.get('request'),dict):
                raise ValueError('Supply the requested fields for '+owner+'.')
            target=self.folder(key)/revision
            original=read_json(target/'workflow-inputs.json')
            if original.get('bom',{}).get('path'):
                inputs.setdefault('bom',{})['path']=original['bom']['path']
            name='answers-'+uuid.uuid4().hex+'.json'
            write_json(target/name,inputs)
            digest=sha256((target/name).read_bytes()).hexdigest()
            row=next(r for r in self.get(key)['revisions'] if r['id']==revision)
            history=[*row.get('answer_history',[]),{'file':name,'sha256':digest,'owner':owner,'submitted':datetime.now(timezone.utc).isoformat()}]
            self.revise(key,revision,answer_file=name,answer_sha256=digest,answer_history=history)
            control.answers={'inputs':inputs,'path':str(target/name)}
            control.condition.notify_all()
            return {'id':revision,'status':'resuming','resumed_owner':owner}

    def start_workflow(self, key, data):
        from .workflow_runtime import NativeRun
        with self.lock:
            job=self.get(key);directory=self.folder(key)
            if job['status']!='ready': raise ValueError('Finish the CAD import first.')
            if isinstance(data,dict) and data.get('submit_answers'):
                raise ValueError('Answer submission now resumes the waiting stage. Refresh the UI and use Submit answers and continue.')
            if any(r.get('mode')=='native' and r['status'] in ACTIVE for j in self.jobs() for r in j['revisions']):
                raise ValueError('A planning workflow is already running. Wait for its result.')
            for name, expected in [('source.step',job.get('source_sha256')),('cad-interpretation.json',job.get('cad_report_sha256'))]:
                if sha256((directory/name).read_bytes()).hexdigest()!=expected:
                    raise ValueError('Saved source/report changed. Import a new run.')
            if not isinstance(data,dict) or set(data)-{'inputs','bom_upload_id','parent_revision_id'}:
                raise ValueError('Supply workflow inputs and an optional uploaded BOM.')
            parent=data.get('parent_revision_id')
            if parent is not None and not any(r['id']==parent and r.get('mode')=='native' for r in job['revisions']):
                raise ValueError('Parent revision does not belong to this assembly.')
            inputs=data.get('inputs',{})
            if not isinstance(inputs,dict): raise ValueError('Workflow inputs must be a JSON object.')
            inputs=json.loads(json.dumps(inputs,allow_nan=False))
            bom_config=inputs.get('bom',{})
            if not isinstance(bom_config,dict) or 'path' in bom_config:
                raise ValueError('Select an uploaded BOM; workflow JSON cannot choose a local file path.')
            upload=None
            if data.get('bom_upload_id'):
                upload=next((u for u in job.get('bom_uploads',[]) if u['id']==data['bom_upload_id']),None)
                if upload is None: raise ValueError('BOM upload does not belong to this assembly.')
                original=directory/'supporting'/upload['id']/upload['filename']
                if sha256(original.read_bytes()).hexdigest()!=upload['sha256']: raise ValueError('Captured BOM changed; upload it again.')
            elif bom_config:
                raise ValueError('BOM settings require a matching uploaded BOM.')
            from .standalone_search_defaults import with_search_defaults
            inputs,search_policy=with_search_defaults(inputs,read_json(directory/'cad-interpretation.json'))
            revision=uuid.uuid4().hex;target=directory/revision
            # Validate the input envelope before enqueueing a durable revision.
            NativeRun(directory/'source.step',target,inputs)
            if search_policy:write_json(target/'search-policy.json',search_policy.model_dump(mode='json'))
            shutil.copyfile(directory/'source.step',target/'source.step')
            shutil.copyfile(directory/'cad-interpretation.json',target/'cad-interpretation.json')
            if upload:
                shutil.copyfile(original,target/upload['filename'])
                inputs['bom']={**bom_config,'path':str(target/upload['filename'])}
            write_json(target/'workflow-inputs.json',inputs)
            row={'id':revision,'mode':'native','title':str(inputs.get('title') or job['name']),
                 'status':'queued','profile':'diagnostic','issues':[], 'stages':[],
                 'bom_upload_id':upload['id'] if upload else None, 'parent_revision_id':parent,
                 'inputs_sha256':sha256((target/'workflow-inputs.json').read_bytes()).hexdigest(),
                 'created':datetime.now(timezone.utc).isoformat(),'release_authorized':False}
            self.update(key,revisions=[*job['revisions'],row])
            self.new_control(key,revision)
            self.executor.submit(self.run_workflow,key,revision)
            return row

    def run_workflow(self, key, revision):
        from .workflow_runtime import NativeRun, schemas
        target=self.folder(key)/revision
        control=self.controls.get((key,revision)) or self.new_control(key,revision)
        try:
            control.checkpoint()
            self.revise(key,revision,status='running',progress_percent=0,current_program='work_instruction.workflow_runtime.NativeRun.prepare')
            row=next(r for r in self.get(key)['revisions'] if r['id']==revision)
            if row.get('inputs_sha256') and sha256((target/'workflow-inputs.json').read_bytes()).hexdigest()!=row['inputs_sha256']:
                raise ValueError('Captured workflow inputs changed before execution.')
            inputs=read_json(target/'workflow-inputs.json')
            write_json(target/'workflow-input-schemas.json',schemas())
            def progress(row):
                control.checkpoint()
                from .workflow_runtime import OWNERS, SOURCE_OWNERS
                with self.lock:
                    current=next(r for r in self.get(key)['revisions'] if r['id']==revision)
                    stages={s['owner']:s for s in current['stages']};stages[row['owner']]=row
                    total=len(set(SOURCE_OWNERS)|{o.id for o in OWNERS}|{'wi_settings','wi_plan','wi_cad_entry','wi_run_records'})
                    done=sum(s['status'] not in {'running','queued'} for s in stages.values())
                    active=next((s['owner'] for s in reversed(list(stages.values())) if s['status']=='running'),None)
                    owner=next((o for o in OWNERS if o.id==active),None)
                    source_programs={'cad_intake_validation':'cad_intake_validation.validate_cad_intake',
                        'cad_native_adapter':'cad_format_adapters.adapt_cad', 'cad_structure':'cad_assembly_structure.build_assembly_structure',
                        'cad_metadata':'cad_metadata_pmi.build_cad_metadata', 'cad_task_parts':'cad_part_catalog.build_part_catalog',
                        'cad_task_features':'cad_feature_recognition.build_part_features', 'cad_coverage':'cad_interpretation_coverage.build_interpretation_coverage'}
                    program=owner.module+'.'+owner.method if owner else source_programs.get(active,active or 'work_instruction.workflow_runtime.NativeRun.publish_workflow')
                    self.revise(key,revision,stages=list(stages.values()),progress_percent=max(current.get('progress_percent',0),min(99,int(100*done/total))),current_program=program)
            report=NativeRun(target/'source.step',target,inputs,
                interpretation=read_json(target/'cad-interpretation.json'),progress=progress,
                await_answers=control.wait_for_answers).run()
            ready=report['status']=='validated_planning_draft'
            control.finish(lambda:self.revise(key,revision,status='ready' if ready else report['status'],
                profile='validated_planning_draft' if report.get('artifact') else 'diagnostic',stages=report['stages'],progress_percent=100,current_program=None,
                coordinator_scope=report.get('coordinator_scope'),
                information=report.get('information',[]),
                issues=[s['owner']+': '+('; '.join(map(str,s.get('missing') or s.get('issues') or []))) for s in report['missing']],
                release_authorized=False))
        except RunStopped:
            for name in ('instructions.html','instructions.json'):(target/name).unlink(missing_ok=True)
            current=next(r for r in self.get(key)['revisions'] if r['id']==revision)
            write_json(target/'workflow-status.json',{'schema_version':'native-workflow-run/1','run_id':revision,'status':'stopped','stages':current.get('stages',[]),'artifact':None,'release_authorized':False})
            self.revise(key,revision,status='stopped',current_program=None,issues=['Stopped by user. Retained reports are partial; rerun creates a new revision.'])
        except Exception as exc:
            issues=[type(exc).__name__+': '+str(exc)]
            current=next(r for r in self.get(key)['revisions'] if r['id']==revision)
            write_json(target/'workflow-status.json',{'schema_version':'native-workflow-run/1','run_id':revision,
                'status':'failed','stages':current.get('stages',[]),'issues':issues,'release_authorized':False,'artifact':None})
            self.revise(key,revision,status='failed',current_program=None,issues=issues)
        finally:
            with control.condition:control.finished=True


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if os.name=='nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, store):
        super().__init__(address, Handler)
        self.store, self.token = store, secrets.token_urlsafe(32)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send(self, status, body, content_type='application/json', download=None):
        if not isinstance(body, bytes): body=json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'none'")
        if download: self.send_header('Content-Disposition', 'attachment; filename="'+download+'"')
        self.end_headers()
        self.wfile.write(body)

    def guard(self, mutation=False):
        port=self.server.server_port
        hosts={f'127.0.0.1:{port}', f'localhost:{port}'}
        if self.headers.get('Host') not in hosts: raise PermissionError('Local access only.')
        origin=self.headers.get('Origin')
        if origin and origin not in {'http://'+h for h in hosts}: raise PermissionError('Cross-site access rejected.')
        if mutation and not secrets.compare_digest(self.headers.get('X-Local-Token',''),self.server.token):
            raise PermissionError('Reload the app before submitting.')

    def route(self, mutation=False):
        try:
            self.guard(mutation)
            path=urlsplit(self.path).path
            store=self.server.store
            if not mutation:
                if path=='/api/workflow/requirements/schema':
                    from .assembly_requirements import RequirementsRequest
                    return self.send(200,RequirementsRequest.model_json_schema(),download='requirement-request-schema.json')
                if path=='/api/workflow/welding/schema':
                    from .welding_input_bridge import WeldingInput
                    return self.send(200,WeldingInput.model_json_schema(),download='scoped-welding-input-schema.json')
                if path=='/api/workflow/joining-drafts/schema':
                    from .joining_draft_bridge import DraftJoiningInput
                    return self.send(200,DraftJoiningInput.model_json_schema(),download='scoped-joining-drafts-schema.json')
                if path=='/api/workflow/settings/schema':
                    from .planning_settings import SettingsRequest
                    return self.send(200,SettingsRequest.model_json_schema(),download='planning-settings-schema.json')
                if path=='/api/workflow/schemas':
                    from .workflow_runtime import schemas
                    return self.send(200,schemas(),download='workflow-input-schemas.json')
                if path=='/api/bootstrap':
                    return self.send(200, {'token':self.server.token, 'jobs':store.jobs(), 'output_directory':str(store.root)})
                if path=='/api/jobs': return self.send(200, store.jobs())
                match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/revisions/([a-f0-9]{32})/welds',path)
                if match:return self.send(200,store.weld_candidates(*match.groups()))
                match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/revisions/([a-f0-9]{32})/questions',path)
                if match:return self.send(200,store.workflow_questions(*match.groups()))
                match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/revisions/([a-f0-9]{32})/inputs',path)
                if match:
                    package=store.workflow_inputs(*match.groups())
                    if urlsplit(self.path).query=='download=1':
                        return self.send(200,package['inputs'],download='engineering-inputs.json')
                    return self.send(200,package)
                match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})',path)
                if match: return self.send(200, store.detail(match[1]))
                match=re.fullmatch(r'/files/([a-f0-9]{32})/(?:([a-f0-9]{32})/)?([\w.-]+)',path)
                if match:
                    key, revision, name=match.groups()
                    if name not in ARTIFACTS:
                        from .workflow_runtime import BY_ID, SOURCE_OWNERS
                        permitted={i+'.json' for i in (*BY_ID,*SOURCE_OWNERS,'wi_settings','parse','wi_plan','wi_sequence','wi_native','instruction-request')}
                        from .cad_entry import STAGES
                        permitted.update('cad-stage-'+stage+'.json' for stage in STAGES)
                        permitted.update({'wi_cad_entry.json','cad-configuration.json','wi_decisions.json','review-snapshot.json','review-edit.json','workflow-connections.json','wi_independent_gap.json','search-checkpoint.json'})
                        if not revision or name not in permitted:raise FileNotFoundError('Artifact unavailable.')
                    directory=store.folder(key)
                    if revision:
                        if revision not in {r['id'] for r in store.get(key)['revisions']}: raise FileNotFoundError('Unknown revision.')
                        directory=directory/revision
                    file=directory/name
                    if not file.resolve().is_relative_to(store.root): raise PermissionError('Artifact outside storage.')
                    mime='text/html; charset=utf-8' if name.endswith('.html') else 'application/json' if name.endswith('.json') else 'application/octet-stream'
                    return self.send(200,file.read_bytes(),mime,name if urlsplit(self.path).query=='download=1' else None)
                names={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}
                if path in names:
                    mime={'/':'text/html; charset=utf-8','/app.js':'text/javascript','/style.css':'text/css'}[path]
                    return self.send(200,(ASSETS/names[path]).read_bytes(),mime)
                raise FileNotFoundError('Not found.')
            length=int(self.headers.get('Content-Length','0'))
            self.connection.settimeout(120)
            if path=='/api/import/upload':
                return self.send(202,store.create(unquote(self.headers.get('X-Filename','')),self.rfile,length))
            match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/bom',path)
            if match: return self.send(201,store.capture_bom(match[1],unquote(self.headers.get('X-Filename','')),self.rfile,length))
            if not 0 < length <= 4*1024*1024: raise ValueError('Invalid request size.')
            data=json.loads(self.rfile.read(length))
            match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/revisions/([a-f0-9]{32})/welds',path)
            if match:return self.send(200,store.weld_candidates(*match.groups(),answers=data))
            match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/control',path)
            if match:
                if not isinstance(data,dict) or set(data)-{'action','revision_id'}:raise ValueError('Supply an action and optional revision ID.')
                return self.send(200,store.control_process(match[1],data.get('revision_id'),data.get('action')))
            if path=='/api/import/path':
                source=Path(data['path']).expanduser()
                if not source.is_absolute() or not source.is_file(): raise ValueError('Supply an existing absolute STEP file path.')
                with source.open('rb') as stream:
                    return self.send(202,store.create(source.name,stream,source.stat().st_size))
            match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/generate',path)
            if match: return self.send(200,store.generate(match[1],data))
            match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/workflow',path)
            if match: return self.send(202,store.start_workflow(match[1],data))
            match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/revisions/([a-f0-9]{32})/answers',path)
            if match:return self.send(200,store.submit_answers(match[1],match[2],data))
            raise FileNotFoundError('Not found.')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # A closed browser/download is not a second HTTP response.
        except PermissionError as exc: self.send(403, {'error':str(exc)})
        except FileNotFoundError as exc: self.send(404, {'error':str(exc)})
        except (ValueError, KeyError, TypeError) as exc: self.send(400, {'error':str(exc)})
        except Exception as exc: self.send(500, {'error':f'{type(exc).__name__}: {exc}'})

    def do_GET(self): self.route()
    def do_POST(self): self.route(True)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Standalone local CAD and authored work instructions app.')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--data-dir',type=Path,default=ROOT/'outputs'/'standalone')
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args(argv)
    try:
        with data_lock(args.data_dir):
            # Bind before recovery so an occupied port never changes saved jobs.
            server=Server(('127.0.0.1',args.port),None)
            try:
                store=Store(args.data_dir)
                server.store=store
                url=f'http://127.0.0.1:{server.server_port}'
                print(f'Stonair work instructions: {url}\nSaved runs: {store.root}\nKeep this window open. Ctrl+C stops the app.',flush=True)
                if not args.no_browser: webbrowser.open(url)
                try: server.serve_forever()
                except KeyboardInterrupt: pass
                finally:
                    for control in tuple(store.controls.values()):
                        try:
                            if not control.finished and not control.stopped:control.command('stop')
                        except ValueError:pass  # Completion can win the shutdown race.
                    store.executor.shutdown(wait=True)
            finally: server.server_close()
    except (OSError, ValueError) as exc:
        parser.exit(1,f'Cannot start local app: {exc}\n')


if __name__=='__main__': main()
