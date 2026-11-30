"""Print-specific regressions from actual preview and independent recheck."""
import re
from work_instruction import generate as renderer
from work_instruction.assembly_contracts import BomRow, BomQuantity
import test_wi_instruction_independent_regressions as manual
import test_wi_instruction_render_review as automatic


def printable(html):
    return re.sub(r'<details\b.*?</details>','',html,flags=re.S)


def test_printed_bom_keeps_per_parent_owner_and_quantity_issue():
    req=manual.manual_render_request(); cat=req.handoff.catalogue
    rows=cat.model.inputs.bom_rows
    row=BomRow(row_id='parent-row',source_id='bom',source_row_id='2',part_id='bolt',parent_part_id='owning-parent-42',
        quantity=BomQuantity(value=2.,unit='piece',basis='per_parent',issue='Verify declared parent quantity'))
    model=cat.model.validated_replace(inputs=cat.model.inputs.validated_replace(bom_rows=(row,*rows)))
    cat=cat.validated_replace(model=model)
    recipe=req.handoff.recipe.validated_replace(catalogue=cat.as_reference())
    handoff=req.handoff.validated_replace(catalogue=cat,recipe=recipe)
    result=renderer.render_instructions(req.validated_replace(handoff=handoff,manifest=req.manifest.validated_replace(recipe=recipe.as_reference())))
    visible=printable(result.html)
    assert 'owning-parent-42' in visible and 'per_parent' in visible
    assert 'Verify declared parent quantity' in visible


def test_printed_automatic_steps_preserve_effects_recovery_and_tool_selection():
    result=renderer.render_instructions(automatic.render_request())
    visible=printable(result.html)
    for label in ('invalidates_action_keys','invalidated_unit_ids','occurrences','joints','inventory'):
        assert label in visible
    assert 'Tool selection and source alternatives' in visible
    assert 'coverage-selection' in visible
