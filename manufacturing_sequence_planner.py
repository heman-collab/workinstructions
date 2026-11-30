"""Candidate operation ordering from local methods and declared engineering facts.

No stock selection, new process invention, machine qualification or scheduling.
An ordered graph is not proof of manufacturing feasibility. Undeclared datum,
workholding and dependency review remain explicit questions.
"""
from copy import deepcopy
from typing import Literal

from pydantic import Field, StrictInt
from routing_requirements import ContractModel

VERSION = 'stonair-manufacturing-sequences-1'


class OperationRef(ContractModel):
    feature_id: str = Field(min_length=1)
    operation_index: StrictInt = Field(gt=0)


class Dependency(ContractModel):
    before: OperationRef
    after: OperationRef
    kind: Literal['datum', 'rough_before_finish', 'inspection_after_work',
                  'preserve_workholding', 'engineering']
    reason: str = Field(min_length=1)
    reference: str = Field(min_length=1)


class OperationRole(ContractModel):
    operation: OperationRef
    role: Literal['roughing', 'finishing', 'inspection']
    reference: str = Field(min_length=1)


class Setup(ContractModel):
    setup_id: str = Field(min_length=1)
    operations: list[OperationRef] = Field(min_length=1)
    datum_reference: str | None = Field(default=None, min_length=1)
    workholding_reference: str | None = Field(default=None, min_length=1)
    orientation_reference: str | None = Field(default=None, min_length=1)


class SequenceDeclaration(ContractModel):
    scenario_id: str = Field(min_length=1)
    route_id: str = Field(min_length=1)
    dependencies: list[Dependency] = Field(default_factory=list)
    roles: list[OperationRole] = Field(default_factory=list)
    setups: list[Setup] = Field(default_factory=list)
    dependency_review_reference: str | None = Field(default=None, min_length=1)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Expected nonempty identity or operation name')
    return value


def _sequence(route, declaration):
    nodes, lookup, methods = [], {}, {}
    stock_features = route['stock_covered_feature_ids']
    covered = route['covered_feature_ids']
    if not covered:
        raise ValueError('Candidate route must declare its target feature scope')
    if len(set(covered)) != len(covered) or len(set(stock_features)) != len(stock_features):
        raise ValueError('Duplicate covered feature identity')
    upstream = deepcopy(route.get('unresolved_preconditions', []))
    for method in route['feature_methods']:
        fid = _text(method['feature_id'])
        if fid in methods or fid in stock_features:
            raise ValueError('Feature has duplicate methods or is already covered by stock')
        if method['status'] not in ('proposed', 'conditional') or method.get('failed_preconditions') or method.get('missing_constraints'):
            raise ValueError('Rejected or dimensionally unresolved method cannot be sequenced')
        if not method['operations']:
            raise ValueError('Feature method must contain operations')
        methods[fid] = method
        if method['status']=='conditional' and not method.get('unresolved_preconditions'):
            upstream.append(dict(feature_id=fid,condition='source_method_remains_conditional'))
        for pending in method.get('unresolved_preconditions', []):
            issue = dict(feature_id=fid, condition=pending)
            if issue not in upstream: upstream.append(issue)
        for index, op in enumerate(method['operations'], 1):
            # Local numeric IDs avoid ambiguous concatenation of CAD IDs.
            oid = f'op-{len(nodes)+1:04d}'
            lookup[(fid,index)] = oid
            nodes.append(dict(id=oid, feature_id=fid, operation_index=index,
                operation=_text(op), rule_id=_text(method['rule_id']),
                source_reference=_text(method['source_reference']),
                source_face_ids=deepcopy(method.get('source_face_ids', [])),
                constraints=deepcopy(method['constraints']),
                limitations=deepcopy(method.get('limitations', [])), setup_id=None))
    if set(methods) | set(stock_features) != set(covered):
        raise ValueError('Route feature coverage disagrees with methods and stock coverage')
    by_id = {n['id']: n for n in nodes}
    edges = {}

    def resolve(ref):
        key=(ref.feature_id,ref.operation_index)
        if key not in lookup: raise ValueError(f'Unknown operation endpoint: {key}')
        return lookup[key]

    def edge(before, after, kind, reason, reference):
        evidence=dict(kind=kind, reason=reason, reference=reference)
        edges.setdefault((before,after), [])
        if evidence not in edges[before,after]: edges[before,after].append(evidence)

    for fid, method in methods.items():
        for i in range(1,len(method['operations'])):
            edge(lookup[fid,i],lookup[fid,i+1],'local_method_order',
                 'Preserve operation order specified by the candidate rule',method['rule_id'])
    roles={}
    for role in declaration.roles:
        oid=resolve(role.operation)
        if oid in roles: raise ValueError('Duplicate operation role declaration')
        if role.role=='inspection' and by_id[oid]['operation']!='inspect':
            raise ValueError('Inspection role requires an existing inspect operation')
        if role.role!='inspection' and by_id[oid]['operation']=='inspect':
            raise ValueError('Inspect operation cannot be roughing or finishing')
        roles[oid]=role
    # Only declared roles justify these edges. Never split a generic mill/turn
    # operation into invented rough/finish passes or invent inspection tasks.
    for before,a in roles.items():
        for after,b in roles.items():
            if before==after or by_id[before]['feature_id']!=by_id[after]['feature_id']: continue
            if a.role=='roughing' and b.role=='finishing':
                edge(before,after,'rough_before_finish','Declared roughing precedes finishing on this feature',f'{a.reference}; {b.reference}')
    for after,node in by_id.items():
        if node['operation']=='inspect' and after in roles and roles[after].role=='inspection':
            for before,other in by_id.items():
                if before!=after and other['feature_id']==node['feature_id'] and other['operation']!='inspect':
                    edge(before,after,'inspection_after_work','Declared final feature inspection follows its manufacturing operations',roles[after].reference)
    for dependency in declaration.dependencies:
        edge(resolve(dependency.before),resolve(dependency.after),dependency.kind,dependency.reason,dependency.reference)
    setup_ids=set()
    questions=[]
    for setup in declaration.setups:
        if setup.setup_id in setup_ids: raise ValueError('Duplicate setup ID')
        setup_ids.add(setup.setup_id)
        for ref in setup.operations:
            node=by_id[resolve(ref)]
            if node['setup_id'] is not None: raise ValueError('Operation assigned to more than one setup')
            node['setup_id']=setup.setup_id
        for field in ('datum_reference','workholding_reference','orientation_reference'):
            if getattr(setup,field) is None:
                questions.append(dict(kind='missing_setup_evidence',setup_id=setup.setup_id,field=field))
    if nodes and not declaration.dependency_review_reference:
        questions.append(dict(kind='dependency_review_missing',reason='Review datum, feature interactions and workholding-removal prerequisites'))
    for node in nodes:
        if node['setup_id'] is None: questions.append(dict(kind='setup_unassigned',operation_id=node['id']))
    for issue in upstream: questions.append(dict(kind='upstream_precondition',detail=issue))
    if route['status']=='conditional' and not upstream:
        questions.append(dict(kind='upstream_conditional',reason='Input route remains conditional'))
    # Kahn ordering exposes the partial order. Lexical tie-breaking is only a
    # reproducible candidate order, never an engineering dependency.
    prerequisites={oid:set() for oid in by_id}
    for before,after in edges: prerequisites[after].add(before)
    remaining=set(by_id); ordered=[]; frontiers=[]
    while remaining:
        ready=sorted(oid for oid in remaining if not prerequisites[oid] & remaining)
        if not ready: break
        frontiers.append(ready)
        ordered.extend(ready); remaining.difference_update(ready)
    blocked=sorted(remaining)
    if blocked:
        questions.append(dict(kind='dependency_cycle',blocked_operation_ids=blocked,
                              reason='Cycle or downstream of a cycle; resolve contradictory prerequisites'))
        ordered=[]
        frontiers=[]
    groups=[]
    for oid in ordered:
        setup_id=by_id[oid]['setup_id']
        # Do not coalesce separated visits: that could violate dependencies.
        if setup_id is None or not groups or groups[-1]['setup_id']!=setup_id:
            groups.append(dict(visit=len(groups)+1,setup_id=setup_id,operation_ids=[]))
        groups[-1]['operation_ids'].append(oid)
    status='blocked' if blocked else 'conditional' if questions else 'proposed_order' if nodes else 'no_creation_operations'
    return dict(route_id=route['id'],status=status,ordered_operations=[deepcopy(by_id[o]) for o in ordered],
        prerequisite_graph=dict(nodes=nodes,edges=[dict(before=a,after=b,evidence=e) for (a,b),e in edges.items()]),
        ready_frontiers=frontiers,setup_groups=groups,unresolved_requirements=questions,
        stock_covered_feature_ids=deepcopy(stock_features),source_route=deepcopy(route),
        declaration=declaration.model_dump(mode='json'),
        ordering_basis='local method order and explicit engineering prerequisites; deterministic ties',
        manufacturing_feasibility='not_assessed',factory_schedule='not_computed')


def plan_manufacturing_sequences(capability_plan, *, declarations=None):
    """Sequence every supplied alternative independently; never select a route.

    Declarations are scoped by scenario_id + route_id. Dependency endpoints use
    feature_id and a one-based index into that feature method's operation list.
    Unknown endpoints fail validation; graph cycles block only that alternative.
    """
    if capability_plan.get('schema_version')!='stonair-feature-capability-plan-1':
        raise ValueError('Expected step 07 feature capability plan')
    known={}; scenario_ids=set()
    for scenario in capability_plan['scenarios']:
        sid=_text(scenario['scenario_id'])
        if sid in scenario_ids: raise ValueError('Duplicate scenario ID')
        scenario_ids.add(sid)
        for route in scenario['routes']:
            key=(sid,_text(route['id']))
            if key in known: raise ValueError('Duplicate route ID within a scenario')
            if route['status'] not in ('proposed','conditional'): raise ValueError('Unsupported candidate status')
            known[key]=route
    mapping={}
    for raw in declarations or []:
        d=SequenceDeclaration.model_validate(raw); key=(d.scenario_id,d.route_id)
        if key not in known or key in mapping: raise ValueError('Unknown or duplicate sequence declaration target')
        mapping[key]=d
    scenarios=[]
    for scenario in capability_plan['scenarios']:
        sid=scenario['scenario_id']
        routes=[_sequence(r,mapping.get((sid,r['id']),SequenceDeclaration(scenario_id=sid,route_id=r['id'])))
                for r in scenario['routes']]
        scenarios.append(dict(scenario_id=sid,routes=routes,
            source_status=scenario['status'],stock=deepcopy(scenario['stock']),
            missing_requirements=deepcopy(scenario.get('missing_requirements',[])),
            candidate_combination_count=scenario['candidate_combination_count'],
            alternatives_truncated=scenario['alternatives_truncated']))
    return dict(schema_version=VERSION,definition_id=capability_plan['definition_id'],
                scenarios=scenarios,selected_route_id=None,
                stock_questions=deepcopy(capability_plan.get('stock_questions',[])),
                source_rules_version=capability_plan['rules_version'],
                scope='Candidate manufacturing order; no machine qualification or factory scheduling')
