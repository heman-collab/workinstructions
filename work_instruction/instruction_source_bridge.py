"""Retain original owner controls and joining declarations through publication."""
from .validation_source_bridge import OriginalSource, assert_context


def requirements(sources):
    result={}
    for source in sources:
        if source.owner!='cad_osha':continue
        for control in source.load().controls:
            value=control.requirement
            if value.requirement_id in result and result[value.requirement_id]!=value:
                raise ValueError('Conflicting safety requirement revisions')
            result[value.requirement_id]=value
    return tuple(result.values())


def describe(sources,catalogue,action=None):
    """Source wording/status, not a newly authored control or engineering verdict."""
    rows=[]
    for source in sources:
        source=OriginalSource.model_validate(source)
        assert_context(source,catalogue.context)
        native=source.load()
        if source.owner=='cad_osha':
            if native.request.catalogue is None or native.request.catalogue.as_reference()!=catalogue.as_reference():
                raise ValueError('Safety instruction source targets another catalogue')
            for control in native.controls:
                req=control.requirement
                if req.due_action_id not in {a.record_id for a in catalogue.actions}:
                    raise ValueError('Safety instruction needs an exact canonical due action')
                if action is not None and req.due_action_id!=action.record_id:continue
                rows.append(f'{control.description} [{req.required_for}; {control.evidence_state}]. Acceptance: {req.acceptance_basis}. Source: {source.reference.record_id} / {req.requirement_id}.')
        elif source.owner=='wi_reviewed_joining':
            specs={s.joint_id:s for s in native.validation.request.specifications}
            for joint in catalogue.model.joints:
                if action is not None and joint.joint_id not in action.joint_ids:continue
                spec=specs.get(joint.joint_id)
                if spec is None or joint.specification!=spec.as_reference():
                    raise ValueError('Instruction joining declaration differs from canonical joint')
                rows.append('Joining source '+spec.record_id+'; method '+str(spec.method)+'; status '+spec.method_status+'.')
    return tuple(rows)


def safety_evidence(verification,requirement):
    if verification.status!='verified' or verification.context_findings:return set()
    if verification.bundle.request.action.record_id!=requirement.due_action_id:return set()
    for source in verification.context_originals:
        if source.owner!='cad_osha':continue
        if source.reference not in verification.bundle.request.environment:continue
        for control in source.load().controls:
            if control.requirement==requirement and control.evidence_state=='verified':
                return set(requirement.evidence_references)
    return set()


def authored_content(recipe,catalogue,declarations):
    from .assembly_contracts import RecipeHandoff
    from .cad_instruction_output import ContentDeclaration
    recipe=RecipeHandoff.model_validate(recipe)
    if recipe.catalogue!=catalogue:raise ValueError('Authored content targets another canonical catalogue')
    if recipe.recipe.origin not in {'manual_recipe','manual_worksheet'}:raise ValueError('Expected authored recipe content')
    result=list(declarations)
    for action in catalogue.actions:
        if any(d.action==action.as_reference() and d.category=='method' for d in result):continue
        steps=[s for s in recipe.recipe.steps if any(a.action_id==action.record_id for a in s.actions)]
        if steps:
            result.append(ContentDeclaration(record_id=recipe.recipe.record_id+':method:'+action.record_id,
                revision=recipe.recipe.revision,action=action.as_reference(),category='method',disposition='supplied',
                text='\n'.join(s.text for s in steps),evidence=(recipe.recipe.as_reference(),),
                author=action.authored_by or 'authored recipe source'))
    return tuple(result)


def unit_hypotheses(result,selected):
    from .subassembly_planner import verified_result
    from .cad_sequence_proposal import UnitHypothesis
    result=verified_result(result)
    candidates={c.scope_id:c for c in result.candidates}
    if not selected or set(selected)-candidates.keys():raise ValueError('Diagnostic units need explicit current selection')
    return tuple(UnitHypothesis(unit_id=identity,occurrence_ids=candidates[identity].members,
        evidence=(result.as_reference(),candidates[identity].as_reference()),
        assumption='Original selected independent-unit candidate; physical build and mounting remain subject to native validation') for identity in selected)
