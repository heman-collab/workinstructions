"""Coverage of supplied CAD targets and declared dependencies, not feasibility.

Upstream feature/stock evidence is retained. Each alternative is checked alone;
independent partial routes cannot jointly satisfy a definition.
"""
from manufacturing_sequence_planner import plan_manufacturing_sequences


def _route_coverage(plan, route):
    issues = []
    def issue(kind, **detail):
        issues.append(dict(kind=kind, **detail))

    validated = plan['validated_constraints']
    targets = validated['feature_constraints']
    if not targets:
        issue('empty_target_scope')
    for item in validated.get('issues', []):
        issue('unresolved_constraint', detail=item)
    for fid in validated.get('empty_feature_ids', []):
        issue('unresolved_feature', feature_id=fid)

    # Rebuild the graph from capability methods and the stored declarations;
    # exported sequence/step metadata is not accepted as proof of coverage.
    declarations = [r['declaration'] for s in plan['sequences']['scenarios'] for r in s['routes']]
    rebuilt = plan_manufacturing_sequences(plan['capabilities'], declarations=declarations)
    scenario = next(s for s in plan['capabilities']['scenarios'] if s['scenario_id'] == route['stock_scenario_id'])
    expected = next(r for s in rebuilt['scenarios'] if s['scenario_id'] == route['stock_scenario_id']
                    for r in s['routes'] if r['route_id'] == route['sequence']['route_id'])
    source = expected['source_route']
    if set(source['covered_feature_ids']) != set(targets):
        issue('target_feature_set_mismatch', missing=sorted(set(targets)-set(source['covered_feature_ids'])),
              extra=sorted(set(source['covered_feature_ids'])-set(targets)))
    stock = scenario['stock']
    if stock['scenario']['status'] != 'declared' or scenario.get('missing_requirements'):
        issue('stock_or_capability_unresolved', requirements=scenario.get('missing_requirements', []))
    states = {f['feature_id']: f for f in stock['feature_states']}
    stock_ids = set(source['stock_covered_feature_ids'])
    methods = {m['feature_id']: m for m in source['feature_methods']}
    features = []
    for fid in targets:
        state = states.get(fid, {})
        if fid in stock_ids:
            declaration = stock['scenario']
            explicit = next((f for f in declaration.get('feature_states', []) if f['feature_id']==fid), None)
            reference = (explicit.get('reference') if explicit and explicit.get('state')=='present_to_target'
                         else declaration.get('target_conformity_reference') if not explicit and
                         declaration.get('form')=='purchased_finished' else None)
            valid = (state.get('state') == 'already_present' and bool(reference)
                     and state.get('reference')==reference and not state.get('issues'))
            if not valid: issue('stock_feature_evidence_missing', feature_id=fid)
            features.append(dict(feature_id=fid, status='covered_by_stock' if valid else 'unresolved',
                                 reference=state.get('reference')))
        elif fid in methods:
            method = methods[fid]
            if state.get('state') != 'transformation_required':
                issue('feature_stock_state_unresolved', feature_id=fid)
            if method['constraints'] != targets[fid]:
                issue('feature_constraint_handoff_mismatch', feature_id=fid)
            features.append(dict(feature_id=fid, status='candidate_operations', operations=method['operations']))
        else:
            issue('feature_without_method_or_stock', feature_id=fid)
            features.append(dict(feature_id=fid, status='missing'))
    for pending in expected['unresolved_requirements']:
        issue('unresolved_sequence_requirement', detail=pending)
    if expected['status'] == 'blocked': issue('dependency_cycle')
    if route['sequence'] != expected:
        issue('sequence_evidence_mismatch')
    nodes = expected['ordered_operations']
    steps = route['steps']
    if len(steps) != len(nodes): issue('operation_count_mismatch')
    step_ids = [s.get('step_id') for s in steps]
    if any(not x for x in step_ids) or len(set(step_ids)) != len(step_ids):
        issue('invalid_step_identity')
    local = {n['id']: s.get('step_id') for n, s in zip(nodes, steps)}
    fields = {'feature_id':'feature_id', 'operation':'process_id', 'rule_id':'rule_id',
              'setup_id':'setup_id', 'constraints':'feature_constraints',
              'source_reference':'source_reference', 'source_face_ids':'source_face_ids'}
    for node, step in zip(nodes, steps):
        if any(node[k] != step.get(v) for k, v in fields.items()) or step.get('cad_definition_id') != plan['definition_id']:
            issue('operation_handoff_mismatch', operation_id=node['id'])
        required = [local.get(e['before']) for e in expected['prerequisite_graph']['edges'] if e['after'] == node['id']]
        if sorted(step.get('requires', [])) != sorted(required, key=str):
            issue('dependency_handoff_mismatch', operation_id=node['id'])
    return dict(status='incomplete' if issues else 'covered', features=features, issues=issues,
                manufacturing_feasibility='not_assessed')


def cad_component_coverage(component):
    """Annotate CAD routes and aggregate only fully covered alternatives."""
    plans = component['cad_planning']
    definitions = []
    route_results = []
    for route in component.get('capability_candidates', []):
        try:
            matches = [p for p in plans if p['definition_id'] == route.get('cad_definition_id')]
            if len(matches) != 1: raise ValueError('Unknown or duplicate CAD definition')
            coverage = _route_coverage(matches[0], route)
        except (KeyError, TypeError, ValueError, StopIteration) as error:
            coverage = dict(status='incomplete', features=[], issues=[dict(kind='invalid_cad_route_evidence', reason=str(error))],
                            manufacturing_feasibility='not_assessed')
        bom = route['scope_coverage']
        bom_status = bom['status']
        bom.update(bom_scope_status=bom_status, cad_scope_status=coverage['status'], cad=coverage)
        if coverage['status'] != 'covered': bom['status'] = 'scope_incomplete'
        elif bom_status == 'no_declared_scope': bom['status'] = 'covers_declared_scope'
        route_results.append(dict(route_id=route.get('id'), definition_id=route.get('cad_definition_id'),
                                  status=bom['status'], cad_scope_status=coverage['status']))
    for plan in plans:
        alternatives = [r for r in route_results if r['definition_id'] == plan['definition_id']]
        definitions.append(dict(definition_id=plan['definition_id'],
            status='covered' if any(r['status']=='covers_declared_scope' for r in alternatives) else 'incomplete',
            alternatives=alternatives,
            issues=[] if alternatives else [dict(kind='no_candidate_route',
                stock_questions=plan['capabilities'].get('stock_questions', []),
                target_feature_ids=list(plan['validated_constraints']['feature_constraints']),
                scenarios=[dict(scenario_id=s['scenario_id'],
                    missing_requirements=s.get('missing_requirements', []),
                    routes=[dict(route_id=r['route_id'],status=r['status'],
                                 unresolved_requirements=r['unresolved_requirements']) for r in s['routes']])
                    for s in plan['sequences']['scenarios']])]))
    return dict(status='covered' if definitions and all(d['status']=='covered' for d in definitions)
                and all(r['definition_id'] in {p['definition_id'] for p in plans} for r in route_results) else 'incomplete',
                definitions=definitions, routes=route_results,
                limitation='Coverage of supplied CAD targets, BOM scope and declared dependencies only; machine qualification and manufacturing feasibility remain unassessed.')
