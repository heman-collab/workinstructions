"""Resolve authored recipe joint references in the existing declaration inventory."""
from hashlib import sha256

from .assembly_contracts import RecipeHandoff
from .reviewed_joining_bridge import JoiningHandoffRequest
from .contract_core import canonical_json_bytes


def bind_recipe_joining(recipe, request):
    recipe = RecipeHandoff.model_validate(recipe)
    request = JoiningHandoffRequest.model_validate(request)
    if recipe.recipe.origin not in {'manual_recipe', 'manual_worksheet'}:
        raise ValueError('Recipe joining input requires authored content')
    # This is reference resolution, not an interpretation of authored prose.
    request.context.assert_extension_of(recipe.recipe.context)
    connection = request.validation_request.connections
    specs = {s.as_reference(): s for s in request.validation_request.specifications}
    joints = recipe.catalogue.model.joints
    if not joints:
        raise ValueError('Authored recipe has no explicit joining references')
    for joint in joints:
        spec = specs.get(joint.specification)
        if spec is None:
            raise ValueError('Missing/stale recipe joining declaration: '+joint.joint_id)
        if (joint.joint_id != spec.joint_id or set(joint.occurrence_ids) != set(spec.occurrence_ids)
                or connection.as_reference() not in joint.connection_evidence):
            raise ValueError('Recipe joining scope or connection mapping differs from current declarations')
    if {j.joint_id for j in joints} != {s.joint_id for s in specs.values()}:
        raise ValueError('Recipe and submitted declaration inventories differ')
    refs = {r.record_id: r for r in request.context.dependencies}
    for record in (recipe.recipe, recipe.catalogue):
        ref = record.as_reference()
        if ref.record_id in refs and refs[ref.record_id] != ref:
            raise ValueError('Stale authored recipe provenance')
        refs[ref.record_id] = ref
    revision = sha256(canonical_json_bytes({'request': request.as_reference().model_dump(mode='json'),
        'recipe': recipe.recipe.as_reference().model_dump(mode='json')})).hexdigest()
    return request.validated_replace(revision=revision,
        context=request.context.validated_replace(dependencies=tuple(refs.values())))
