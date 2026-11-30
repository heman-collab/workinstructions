from __future__ import annotations

import re

FEATURES = {
    'machined_features': (r'\bmachin(?:ed|ing)\b', r'\bmill|\bmachin|\bdrill|\bbor(?:e|ing)\b|\bturn', None),
    'head_or_flange': (r'\bflange\b|\bhex\b|\bhead(?:ed)?\b', r'\bforg|\bupset|\bhead(?:ing)?\b|\bcold[\s-]*form',
                       r'\bturn|\bmachin|\bmill'),
    'thread': (r'\bthread|\bM\d+(?:[.,]\d+)?\s*[x×]\s*\d', r'\bthread|\broll|\btap', None),
    'holes': (r'\bholes?\b|\bbores?\b|\bopenings?\b', r'\bdrill|\bpunch|\bpierc|\bbor(?:e|ing)\b|\blaser|\bwater\s*-?jet|\bplasma', None),
    'formed_walls': (r'\btray\b|\bbox\b|\bpan\b|\bhousing\b|\bcan\b', r'\bbend|\bfold|\bdraw|\bform|\bpress|\bcast|\bmould|\bmold|\bweld|\bstamp', None),
}
STATE = (r'quench\w*\s+(?:and|&)\s+temper\w*|\bT\d{1,2}\b|\bH\d{2,3}\b|quench\w*|temper(?:ed|ing)?|anneal\w*|'
         r'age[\s-]*harden\w*|harden\w*|normali[sz]\w*|solution[\s-]*treat\w*')
STATE_STEPS = r'heat[\s-]*treat|\bquench|\btemper|\banneal|\bage(?:ing)?\b|\bharden|\bnormali[sz]|solution|\bcure'
STATE_INCOMING = r'incoming|as[\s-]*supplied|stock\s+condition|supplied\s+in|purchased\s+in'
FORM_CHANGE = r'\bbinder|\bslurr|\bpaste\b|\bcoat|\bcollector|\belectrode|\bcalender|\blaminat|\bcell\s+assembl'
TRANSITIONS = (
    (r'\bT\d', r'solution|\bage(?:ing|d)?\b|precipitation|\bT\d'),
    (r'\bH\d', r'strain|cold[\s-]*work|stabili[sz]|\bH\d'),
    (r'quench\w*\s+(?:and|&)\s+temper', r'quench\w*\s+(?:and|&)\s+temper|\btemper'),
    (r'anneal', r'anneal'),
    (r'normali[sz]', r'normali[sz]'),
    (r'harden|quench', r'harden|quench'),
    (r'temper', r'temper'),
    (r'solution', r'solution'),
)
GENERIC_STATE_STEP = r'heat[\s-]*treat'
NEGATION = r'\b(?:no|not|without|non)\b[\w\s-]{0,25}$'


def stated(pattern, text):
    for match in re.finditer(pattern, text, re.I):
        clause = re.split(r'[;,.]', text[:match.start()])[-1]
        if not re.search(NEGATION, clause, re.I):
            phrase = re.split(r'[;,.]', text[match.start():])[0].strip()
            return phrase[:80] or match.group(0)
    return None


def declared_scope(component):
    parse = ((component.get('interpretation') or {}).get('description_parse') or {}).get('inputs') or {}
    description = str(component.get('description') or parse.get('description') or '')
    specs = ' '.join(str(v) for s in component.get('source_specifications') or [] for v in s.values() if v) or str(parse.get('specification') or '')
    text = description + ' ; ' + specs
    phrases = {name: stated(declared, description) for name, (declared, _, _) in FEATURES.items()}
    features = [name for name, phrase in phrases.items() if phrase]
    state_text = specs + ' ; ' + description
    states = list(dict.fromkeys(m.group(0).strip(' -') for m in re.finditer(STATE, state_text, re.I)
                                if not re.search(NEGATION, re.split(r'[;,.]', state_text[:m.start()])[-1], re.I)))
    exclusions = list(dict.fromkeys(x.strip() for m in re.finditer(r'\bno\s+([^;.]+)', text, re.I)
                                    for x in re.split(r',|\bor\b|\band\b', m.group(1)) if x.strip()))
    only = list(dict.fromkeys(m.group(1).strip() for m in re.finditer(r'([\w\s-]{3,40}?)\s+only\b', text, re.I)))
    return {'features': features, 'feature_phrases': {k: v for k, v in phrases.items() if v},
            'material_states': states, 'exclusions': exclusions, 'restricted_to': only,
            'incoming_condition_stated': bool(re.search(STATE_INCOMING, text, re.I)), 'text': text}


def route_steps(route):
    return [str(s.get('process') or s.get('operation') or s.get('process_id') or '') for s in route.get('steps', [])]


def route_coverage(declared, steps):
    joined = ' | '.join(steps)
    def steps_matching(pattern):return [i for i, s in enumerate(steps) if re.search(pattern, s, re.I)]
    requirements = []
    for name in declared['features']:
        _, produces, might = FEATURES[name]
        covered_by = steps_matching(produces)
        if covered_by:status, reason = 'covered', 'A route step performs this feature'
        elif might and steps_matching(might):
            covered_by = steps_matching(might)
            status, reason = 'uncertain', 'Only a general step could produce it (e.g. turning from stock that already covers it); not established'
        else:status, reason = 'missing', 'No route step produces this declared feature'
        requirements.append({'kind': 'feature', 'requirement': name.replace('_', ' '), 'status': status, 'reason': reason,
                             'stated_as': (declared.get('feature_phrases') or {}).get(name), 'covered_by_steps': covered_by})
    for state in declared['material_states']:
        produces = next((step for pattern, step in TRANSITIONS if re.search(pattern, state, re.I)), None)
        covered_by = steps_matching(produces) if produces else []
        other = [i for i in steps_matching(STATE_STEPS) if i not in covered_by]
        if covered_by:status, reason = 'covered', 'A route step produces this material state'
        elif other and any(re.search(GENERIC_STATE_STEP, steps[i], re.I) for i in other):
            covered_by = other
            status, reason = 'uncertain', 'A general heat treatment step does not state that it produces ' + state
        elif other:
            covered_by = other
            status, reason = 'missing', 'The route changes the material to a different state, not ' + state
        elif declared['incoming_condition_stated']:status, reason = 'covered', 'BOM states the condition is the incoming stock condition'
        else:status, reason = 'unresolved', 'Incoming stock condition or required transformation not established; no heat treatment is inserted'
        requirements.append({'kind': 'material_state', 'requirement': state, 'status': status, 'reason': reason,
                             'covered_by_steps': covered_by})
    out_of_scope = []
    for step in steps:
        excluded = [x for x in declared['exclusions'] if re.search(r'\b' + re.escape(x.split()[-1].rstrip('s')), step, re.I)]
        if excluded:out_of_scope.append({'step': step, 'reason': 'BOM excludes: ' + ', '.join(excluded)})
        elif declared['restricted_to'] and re.search(FORM_CHANGE, step, re.I):
            out_of_scope.append({'step': step, 'reason': 'BOM limits the item to "' + declared['restricted_to'][0] + ' only"; this step makes a different product form'})
    statuses = {r['status'] for r in requirements}
    status = ('scope_conflict' if out_of_scope else 'scope_incomplete' if statuses & {'missing', 'uncertain', 'unresolved'}
              else 'covers_declared_scope' if requirements else 'no_declared_scope')
    return {'status': status, 'requirements': requirements, 'out_of_scope_steps': out_of_scope}


def _bom_component_scope(component):
    declared = declared_scope(component)
    routes, coverages = [], []
    features = [{'kind': f} if isinstance(f, str) else f for f in (component.get('interpretation') or {}).get('features') or []]
    for collection in ('reference_candidates', 'capability_candidates'):
        for index, route in enumerate(component.get(collection) or []):
            route['scope_coverage'] = route_coverage(declared, route_steps(route))
            route['scope_coverage'].update(
                declared_text=declared['text'],
                inferred_features=[{'feature': f.get('id'), 'kind': f.get('kind'),
                                    **{k: v for k, v in ((component.get('interpretation') or {}).get('feature_evidence') or {}).get(f.get('id'), {}).items()
                                       if k in ('reason', 'likelihood', 'condition')}}
                                   for f in features],
                unknown_scope=list(component.get('missing_requirements') or []))
            coverages.append(route['scope_coverage'])
            routes.append({'route': f'{collection}:{index}', 'status': route['scope_coverage']['status']})
    requirements = [r for c in coverages for r in c['requirements']] or route_coverage(declared, [])['requirements']
    covered = {r['requirement'] for r in requirements if r['status'] == 'covered'}
    uncovered = list({r['requirement']: r for r in requirements if r['requirement'] not in covered}.values())
    if not routes:status = 'no_route' if declared['features'] or declared['material_states'] else 'no_route_no_declared_scope'
    elif any(r['status'] == 'covers_declared_scope' for r in routes):status = 'a_route_covers_declared_scope'
    else:status = 'no_route_covers_declared_scope'
    return {'status': status, 'declared': {k: v for k, v in declared.items() if k != 'text'}, 'routes': routes,
            'uncovered_requirements': uncovered,
            'limitation': 'Checks the scope the BOM row states; unstated features (drawing, CAD) remain unknown, not covered.'}


def component_scope(component):
    result = _bom_component_scope(component)
    if 'cad_planning' not in component:
        return result
    from .cad_scope_coverage import cad_component_coverage
    cad = cad_component_coverage(component)
    result.update(bom_scope_status=result['status'], cad_scope_status=cad['status'], cad=cad,
                  status='a_route_covers_declared_scope' if cad['status']=='covered' else 'no_route_covers_declared_scope',
                  limitation=cad['limitation'])
    result['routes'] = [{'route': f'{collection}:{i}', 'status': route['scope_coverage']['status']}
                        for collection in ('reference_candidates', 'capability_candidates')
                        for i, route in enumerate(component.get(collection, []))]
    return result
