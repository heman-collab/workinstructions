from __future__ import annotations

from copy import copy
import hashlib
import json
from pathlib import Path
import threading
import time

STAGE_PROMPTS = (
    ('discovery_extraction', 'Return at most two candidates'),
    ('contextual_scenario', 'Construct ONE internally coherent'),
    ('contextual_repair', 'Fill only the missing numeric choices'),
    ('consistency_repair', 'Revise ONLY the listed numeric choices'),
    ('calculation_plan', 'You are a process calculation planner'),
    ('process_engineering', 'You are a domain-independent manufacturing process engineer'),
    ('provisional_generation', 'Generate one provisional engineering model'),
    ('description', 'Interpret a BOM row'),
)


def stage_of(instructions, payload=None):
    text = str(instructions or '')
    stage = next((name for name, prefix in STAGE_PROMPTS if text.startswith(prefix)), 'other')
    if stage == 'calculation_plan' and isinstance(payload, dict) and 'missing_parameters' in payload:
        return 'assumption_resolution'
    return stage


def outcome_of(exc):
    message = str(exc).casefold()
    if any(w in message for w in ('incomplete', 'truncat', 'output budget', 'length')):return 'truncated'
    if any(w in message for w in ('deadline', 'timed out', 'timeout')):return 'timeout'
    if isinstance(exc, (ValueError, KeyError, TypeError, json.JSONDecodeError)):return 'invalid_response'
    return 'error'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class Ledger:
    def __init__(self, folder, max_calls=None, max_seconds=None, event_sink=None):
        self.folder = Path(folder);(self.folder / 'responses').mkdir(parents=True, exist_ok=True)
        self.max_calls, self.max_seconds = max_calls, max_seconds
        self.calls = 0;self.spent = 0.0;self.lock = threading.Lock();self.rows = []
        self.event_sink = event_sink

    def record(self, row):
        self.rows.append(row)
        with (self.folder / 'model_calls.jsonl').open('a', encoding='utf-8') as f:f.write(json.dumps(row, default=str) + '\n')
        (self.folder / 'model_calls_summary.json').write_text(json.dumps(self.summary(), indent=2), encoding='utf-8')
        if self.event_sink is not None:self.event_sink(row)

    def summary(self):
        stages = {}
        for row in self.rows:
            s = stages.setdefault(row['stage'], {'calls': 0, 'cache_hits': 0, 'outcomes': {}, 'completion_reasons': {},
                                                 'latency_s': [], 'payload_chars': [], 'prompt_tokens': 0, 'completion_tokens': 0})
            if row['outcome'] == 'cache_hit':s['cache_hits'] += 1;continue
            s['calls'] += 1;s['outcomes'][row['outcome']] = s['outcomes'].get(row['outcome'], 0) + 1
            if row.get('completion_reason'):s['completion_reasons'][row['completion_reason']] = s['completion_reasons'].get(row['completion_reason'], 0) + 1
            s['latency_s'].append(row['latency_s']);s['payload_chars'].append(row['payload_chars'])
            s['prompt_tokens'] += row.get('prompt_tokens') or 0;s['completion_tokens'] += row.get('completion_tokens') or 0
        for s in stages.values():
            for key in ('latency_s', 'payload_chars'):
                values = s.pop(key)
                s[key] = {'mean': round(sum(values) / len(values), 2), 'max': max(values), 'total': round(sum(values), 2)} if values else None
        return {'stages': stages, 'model_calls': self.calls, 'model_seconds': round(self.spent, 1),
                'budgets': {'max_calls': self.max_calls, 'max_seconds': self.max_seconds}}


class MeteredModel:
    def __init__(self, model, folder=None, max_calls=None, max_seconds=None, cache=True, ledger=None, event_sink=None):
        self.__dict__.update(model=model, ledger=ledger or Ledger(folder, max_calls, max_seconds,event_sink), cache=cache)

    def __getattr__(self, name):return getattr(self.__dict__['model'], name)

    def __setattr__(self, name, value):
        if name in self.__dict__:self.__dict__[name] = value
        else:setattr(self.__dict__['model'], name, value)

    def __copy__(self):
        return MeteredModel(copy(self.model), cache=self.cache, ledger=self.ledger)

    def note_cache_hit(self, stage):
        self.ledger.record({'stage': stage, 'outcome': 'cache_hit', 'source': 'caller_cache', 'at': time.time()})

    def _call(self, stage, request, run):
        key = digest({'model': getattr(self.model, 'identity', None), 'request': request,
                      'settings': {'options': getattr(self.model, 'options', None), 'think': getattr(self.model, 'think', None)}})
        stored = self.ledger.folder / 'responses' / (key + '.json')
        size = len(json.dumps(request.get('payload'), ensure_ascii=False, default=str))
        if self.cache and stored.exists():
            self.ledger.record({'stage': stage, 'outcome': 'cache_hit', 'source': 'response_store', 'key': key, 'payload_chars': size, 'at': time.time()})
            return json.loads(stored.read_text(encoding='utf-8'))
        ledger = self.ledger
        if (ledger.max_calls is not None and ledger.calls >= ledger.max_calls) or (ledger.max_seconds is not None and ledger.spent >= ledger.max_seconds):
            ledger.record({'stage': stage, 'outcome': 'budget_exhausted', 'key': key, 'payload_chars': size, 'latency_s': 0, 'at': time.time()})
            raise RuntimeError('Local-model budget exhausted for this run; completed calls are stored, so a rerun resumes from here')
        with ledger.lock:  # one inference at a time
            ledger.calls += 1;started = time.monotonic()
            try:result = run();outcome = 'ok';error = None
            except Exception as exc:result = None;outcome = outcome_of(exc);error = exc
            latency = time.monotonic() - started;ledger.spent += latency
        metrics = getattr(self.model, 'last_metrics', None) or {}
        ledger.record({'stage': stage, 'outcome': outcome, 'key': key, 'payload_chars': size, 'latency_s': round(latency, 3),
                       'completion_reason': metrics.get('done_reason') or metrics.get('finish_reason'),
                       'prompt_tokens': metrics.get('prompt_eval_count') if metrics.get('prompt_eval_count') is not None else metrics.get('prompt_tokens'),
                       'completion_tokens': metrics.get('eval_count') if metrics.get('eval_count') is not None else metrics.get('completion_tokens'),
                       'error': str(error)[:300] if error else None, 'at': time.time()})
        if error:raise error
        if self.cache:stored.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
        return result

    def structured(self, payload, schema, instructions):
        request = {'payload': payload, 'schema': schema, 'instructions': instructions}
        return self._call(stage_of(instructions, payload), request, lambda: self.model.structured(payload, schema, instructions))

    def expand(self, payload):
        from process_engineering_agent import Expansion, PROMPT
        return self.structured(payload, Expansion.model_json_schema(), PROMPT)

    def interpret(self, payload):
        return self._call('description', {'payload': payload, 'method': 'interpret'}, lambda: self.model.interpret(payload))


def metered(model, folder, **budgets):
    return None if model is None else MeteredModel(model, folder, **budgets)


def run_record_sink(store, manifest, *, provider, model_revision):
    """Bind reported call metrics to an existing run; this makes no model call."""
    from datetime import datetime,timezone
    from uuid import uuid4
    from run_records import RunEvent,ModelTelemetry
    from work_instruction.assembly_contracts import RecordReference
    session=uuid4().hex;started=time.monotonic_ns();counter=0
    def record(row):
        nonlocal counter
        counter+=1
        outcome={'ok':'response','cache_hit':'cache_hit','budget_exhausted':'budget_limited','cancelled':'cancelled'}.get(row['outcome'],'failed')
        telemetry=ModelTelemetry(provider=provider,model_revision=model_revision,outcome=outcome,
            input_tokens=row.get('prompt_tokens'),output_tokens=row.get('completion_tokens'),
            latency_ns=round(row['latency_s']*1_000_000_000) if row.get('latency_s') is not None else None)
        original=RecordReference(record_id='meter:'+session+':'+str(counter),revision='1',record_sha256=digest(row))
        return store.append_event(RunEvent(event_id=original.record_id,run_id=manifest.run_id,owner_id='meter',
            stage_id=row['stage'],attempt_id=session,timestamp=datetime.now(timezone.utc),clock_session_id=session,
            elapsed_ns=time.monotonic_ns()-started,context=manifest.context,kind='model_call',
            message='Original model-meter call/cache outcome; reported metrics only',telemetry=telemetry,related_records=(original,)),
            expected_manifest=manifest.as_reference())
    return record
