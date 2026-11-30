"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from itertools import product

import json

from pathlib import Path

VERSION = "mechanical-description-capabilities-3"

CAPABILITIES = json.loads(Path(__file__).with_name("process_capabilities.json").read_text(encoding="utf-8"))["capabilities"]

# Separate entry point: legacy BOM planning continues to use CAPABILITIES only.
FEATURE_POLICY = json.loads(Path(__file__).with_name("process_capabilities.json").read_text(encoding="utf-8"))["feature_routing"]

def read_requirements(raw_fields):
    """Only explicit engineering fields are eligible; no process-text inference."""
    fields = {str(k).strip().lower().replace(" ", "_"): v for k, v in raw_fields.items()}
    features = fields.get("features")
    if isinstance(features, str):
        try:
            features = json.loads(features)
        except json.JSONDecodeError as exc:
            raise ValueError("features must be a JSON array of geometric requirements") from exc
    stock = fields.get("stock_form")
    if stock is not None and not isinstance(stock, str):
        raise ValueError("stock_form must be a string")
    return features, stock.strip().lower() if stock else None

def _ordered_features(features):
    if not isinstance(features, list):
        raise ValueError("features must be an array")
    nodes = {}
    for index, raw in enumerate(features):
        feature = {"kind": raw} if isinstance(raw, str) else raw
        if not isinstance(feature, dict) or set(feature) - {"id", "kind", "depends_on"}:
            raise ValueError("Feature schema is id, kind, depends_on; unsupported properties require an adapter")
        kind = feature.get("kind")
        ident = feature.get("id", f"feature_{index + 1}")
        deps = feature.get("depends_on", [])
        if not isinstance(kind, str) or not kind or not isinstance(ident, str) or not ident:
            raise ValueError("Feature kind and id must be nonempty strings")
        if ident in nodes:
            raise ValueError("Duplicate feature ID")
        if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
            raise ValueError("depends_on must contain feature IDs")
        nodes[ident] = {"id": ident, "kind": kind, "depends_on": deps}
    if any(dep not in nodes for node in nodes.values() for dep in node["depends_on"]):
        raise ValueError("Unknown feature dependency")
    ordered, remaining = [], dict(nodes)
    while remaining:
        ready = sorted(k for k, v in remaining.items() if all(d not in remaining for d in v["depends_on"]))
        if not ready:
            raise ValueError("Cyclic feature dependencies")
        ordered.extend(remaining.pop(k) for k in ready)
    return ordered

def plan_capabilities(material_class, *, features=None, stock_form=None, assembly=False, max_routes=32):
    """Plan supplied goals only. Unknown goals block a complete candidate route."""
    if isinstance(max_routes, bool) or not isinstance(max_routes, int) or max_routes < 1:
        raise ValueError("max_routes must be a positive integer")
    ordered = _ordered_features([] if features is None else features)
    result = {"material_family": material_class, "stock_form": stock_form,
              "features": ordered, "routes": [], "missing_requirements": [],
              "unsupported_features": [], "alternatives_truncated": False,
              "planning_basis": "material_stock_and_geometric_goals", "part_names_used": False}
    # Hierarchy establishes a join requirement, not its joining technology.
    if assembly:
        result.update(status="assembly_dependency_only", reason="BOM hierarchy identifies assembly; joint geometry and joining requirements are needed")
        result["missing_requirements"] = ["joint definitions and joining requirements"]
        return result
    if material_class in {"unknown", "mixed"}:
        result["missing_requirements"].append("resolved bulk material or separate workpieces")
    if not stock_form:
        result["missing_requirements"].append("stock_form")
    if not ordered:
        result["missing_requirements"].append("geometric features from BOM, drawing or CAD")
    choices = []
    for feature in ordered:
        compatible = [r for r in CAPABILITIES if r["goal"] == feature["kind"]
                      and material_class in r["materials"] and stock_form in r["stock"]]
        if not compatible:
            result["unsupported_features"].append(feature)
        choices.append(compatible)
    if result["missing_requirements"] or result["unsupported_features"]:
        result.update(status="unresolved", reason="Missing engineering inputs or no compatible process capability for a requested feature")
        return result
    total = 1
    for options in choices:
        total *= len(options)
    result["candidate_combination_count"] = total
    result["alternatives_truncated"] = total > max_routes
    for index, combination in enumerate(product(*choices)):
        if index == max_routes:
            break
        steps, terminals = [], {}
        for feature, capability in zip(ordered, combination):
            prerequisites = [terminals[d] for d in feature["depends_on"]]
            for op_index, operation in enumerate(capability["operations"]):
                step_id = f"{feature['id']}:{op_index + 1}"
                steps.append({"id": step_id, "operation": operation, "feature_id": feature["id"],
                              "goal": feature["kind"], "requires": list(prerequisites)})
                prerequisites = [step_id]
            terminals[feature["id"]] = steps[-1]["id"]
        result["routes"].append({"id": f"capability_route_{index + 1}",
            "operations": [s["operation"] for s in steps], "operation_plan": steps,
            "scope": "supplied_features_only",
            "requires_engineering_validation": ["dimensions and tolerances", "tool access and fixturing",
                "feature interactions and sequencing", "stock preparation and finishing",
                "qualified material grade and process settings"]})
    result.update(status="proposed_alternatives", reason="Composed process candidates for supplied geometric goals; manufacturing feasibility remains unverified")
    return result


def plan_feature_capabilities(adapted_part, *, stock_scenarios=None,
                              material_class=None, material_reference=None,
                              checks=None, max_routes=32):
    """Compose feature-linked candidates from validated constraints and stock.

    Checks are evidence-backed assertions scoped to scenario, feature and rule.
    Unknown engineering checks yield conditional candidates; failures reject the
    affected method. Missing dimensions/material/confirmed stock block composed
    routes. Outputs are not manufacturing approval or cross-feature sequencing.
    """
    from copy import deepcopy
    from math import isfinite
    from stock_state_planner import plan_stock_state
    from .process_requirements import validate_feature_constraints

    if isinstance(max_routes, bool) or not isinstance(max_routes, int) or max_routes < 1:
        raise ValueError('max_routes must be a positive integer')
    if material_class is not None and (not isinstance(material_class, str) or not material_class.strip()):
        raise ValueError('material_class must be nonempty text or null')
    constraints = validate_feature_constraints(adapted_part['requirements_input'])
    stocks = plan_stock_state(adapted_part, stock_scenarios)
    features = {f['id']: f for f in adapted_part['features']}
    rules = {r['id']: r for r in FEATURE_POLICY['rules']}
    scenario_ids = {s['scenario']['scenario_id'] for s in stocks['scenarios']}
    assertions = {}
    for check in checks or []:
        if not isinstance(check, dict) or set(check) != {'scenario_id','feature_id','rule_id','condition','status','reference'}:
            raise ValueError('Check requires scenario_id, feature_id, rule_id, condition, status, reference')
        if check['scenario_id'] not in scenario_ids or check['feature_id'] not in features or check['rule_id'] not in rules:
            raise ValueError('Check references unknown scenario, feature or rule')
        rule = rules[check['rule_id']]
        if rule['goal'] != features[check['feature_id']]['kind']:
            raise ValueError('Check rule does not apply to this feature goal')
        if check['condition'] not in rule['preconditions'] + ['qualified_material_grade']:
            raise ValueError('Check cannot override a derived precondition')
        if check['status'] not in ('passed','failed','unknown') or not isinstance(check['reference'], str) or not check['reference'].strip():
            raise ValueError('Check requires valid status and nonempty evidence reference')
        key = tuple(check[k] for k in ('scenario_id','feature_id','rule_id','condition'))
        if key in assertions: raise ValueError('Duplicate check; resolve conflicting assertions explicitly')
        assertions[key] = deepcopy(check)
    output = dict(schema_version='stonair-feature-capability-plan-1',
        rules_version=FEATURE_POLICY['version'], definition_id=adapted_part['definition_id'],
        material_class=material_class, material_reference=material_reference,
        scenarios=[], selected_route_id=None, sequencing_status='not_assessed',
        manufacturing_feasibility='not_assessed', stock_questions=stocks['questions'])
    for stock in stocks['scenarios']:
        sid = stock['scenario']['scenario_id']
        sc = dict(scenario_id=sid, stock=deepcopy(stock), feature_results=[], routes=[],
                  missing_requirements=[], candidate_combination_count=0, alternatives_truncated=False)
        if stock['scenario']['status'] != 'declared': sc['missing_requirements'].append('confirmed_stock_scenario')
        if stock['scenario']['form'] == 'unknown': sc['missing_requirements'].append('stock_form')
        if stock['scenario']['make_buy'] == 'unknown': sc['missing_requirements'].append('make_buy')
        if not stock['scenario']['material']: sc['missing_requirements'].append('stock_material')
        if material_class not in {m for r in rules.values() for m in r['materials']}:
            sc['missing_requirements'].append('supported_material_family')
        if not isinstance(material_reference, str) or not material_reference.strip():
            sc['missing_requirements'].append('material_family_evidence')
        if not features: sc['missing_requirements'].append('target_feature_scope')
        # Conflicting part-level evidence cannot be hidden behind a family label.
        for issue in constraints['issues']:
            sc['missing_requirements'].append(f"constraint:{issue['owner_id']}:{issue['property']}:{issue['status']}")
        choices = []
        for state in stock['feature_states']:
            fid = state['feature_id']; f = features[fid]
            fr = dict(feature_id=fid, kind=f['kind'], stock_state=deepcopy(state), candidates=[], rejected_methods=[])
            if state['state'] == 'already_present':
                fr['status']='covered_by_stock'; choices.append([None])
            elif state['state'] != 'transformation_required':
                fr['status']='unresolved'; choices.append([])
            else:
                values = constraints['feature_constraints'][fid]
                for rule in rules.values():
                    raw = f['source_record']
                    if rule['goal'] != f['kind'] or material_class not in rule['materials'] or stock['scenario']['form'] not in rule['stock']: continue
                    if 'profile_types' in rule and raw.get('profile_type') not in rule['profile_types']: continue
                    if 'geometric_forms' in rule and raw.get('form') not in rule['geometric_forms']: continue
                    missing = [p for p in rule['required_constraints'] if p not in values or values[p]['status'] != 'resolved']
                    failed, pending, evidence = [], [], []
                    for condition in ['qualified_material_grade'] + rule['preconditions']:
                        assertion = assertions.get((sid,fid,rule['id'],condition))
                        if assertion and assertion['status']=='failed':
                            evidence.append(assertion); failed.append(condition); continue
                        # Known geometry contradicts a passed assertion; never
                        # let an external checkbox override the source profile.
                        if condition == 'target_axis_established':
                            axis=raw.get('axis_direction')
                            valid=isinstance(axis,list) and len(axis)==3 and all(type(v) in (int,float) and isfinite(v) for v in axis) and sum(v*v for v in axis)>0
                            if not valid: pending.append(condition); continue
                        if condition == 'single_counterbore_entrance':
                            entrances=raw.get('entrance_features',[])
                            if len(entrances)!=1 or entrances[0].get('type')!='counterbore':
                                failed.append(condition); continue
                        if assertion:
                            evidence.append(assertion)
                            if assertion['status']=='failed': failed.append(condition)
                            elif assertion['status']=='unknown': pending.append(condition)
                        else: pending.append(condition)
                    candidate=dict(rule_id=rule['id'],feature_id=fid,operations=list(rule['operations']),
                        constraints=deepcopy(values),source_reference=f['source_reference'],
                        source_face_ids=deepcopy(raw.get('face_ids',[])),
                        missing_constraints=missing,unresolved_preconditions=pending,
                        failed_preconditions=failed,check_evidence=evidence,limitations=list(rule['limitations']))
                    if failed or missing:
                        candidate['status']='rejected' if failed else 'unresolved_dimensions'
                        fr['rejected_methods'].append(candidate)
                    else:
                        candidate['status']='conditional' if pending else 'proposed'
                        fr['candidates'].append(candidate)
                fr['status']='candidate_methods' if fr['candidates'] else 'unsupported_or_unresolved'
                choices.append(fr['candidates'])
            sc['feature_results'].append(fr)
        total=1
        for opts in choices: total*=len(opts)
        if not choices or sc['missing_requirements']: total=0
        sc['candidate_combination_count']=total
        sc['alternatives_truncated']=total>max_routes
        if total:
            for n, combination in enumerate(product(*choices)):
                if n>=max_routes: break
                groups=[]; unresolved=[]
                for candidate in combination:
                    if candidate is None: continue
                    groups.append(deepcopy(candidate))
                    unresolved.extend(dict(feature_id=candidate['feature_id'],condition=p) for p in candidate['unresolved_preconditions'])
                sc['routes'].append(dict(id=f'{sid}:candidate:{n+1}',
                    status='conditional' if unresolved else 'proposed',
                    feature_methods=groups,covered_feature_ids=list(features),
                    stock_covered_feature_ids=[r['feature_id'] for r in sc['feature_results'] if r['status']=='covered_by_stock'],
                    unresolved_preconditions=unresolved,
                    sequencing_status='not_assessed',manufacturing_feasibility='not_assessed'))
        sc['status']='proposed_alternatives' if sc['routes'] else 'unresolved'
        output['scenarios'].append(sc)
    return output
