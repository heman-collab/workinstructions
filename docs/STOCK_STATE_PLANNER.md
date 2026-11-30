# Stock state planner (step 04)

`plan_stock_state(adapted_part, scenarios=None)` consumes one step 03 definition
and returns independent incoming-stock scenarios. Step 01 requirements are
revalidated. No scenario is automatically selected and no process is assigned.

With no stock declarations, the result is `stock_undeclared`. Form suggestions
(bar for an external cylinder, tube for a channel, preform or purchased finished)
are labeled proposals. They include no assumed dimensions or material.

## Scenario input

Required fields: `scenario_id`, `status` (`declared` or `proposed`), `form`,
`basis`, and `evidence` (step 01 source/reference records). Forms supported are
bar, tube, plate, billet, preform, purchased_finished and unknown.

Optional fields:

- `make_buy`: make, buy or unknown; defaults to unknown.
- `material`: declared incoming material/grade; omission remains a question.
- `cross_section`: round, rectangular or unknown.
- `diameter`, `length`: numeric value/unit objects, converted through step 01.
- `feature_states`: feature_id, state (present_to_target, absent or unknown),
  and a supporting reference. IDs must belong to the adapted definition.
- `target_conformity_reference`: explicit whole-target conformity declaration,
  allowed only for purchased_finished stock. This is declared evidence, not
  independent supplier certification or a conclusion derived from CAD.

## Decisions and limits

An explicit present-to-target state marks that feature `already_present`. An
explicit absent state marks it `transformation_required`. The planner does not
choose drilling, turning, milling or another method. Unsupported target geometry
and unresolved target measurements cannot be resolved by a stock declaration.

For one complete external-cylinder target and explicitly round bar, known stock
diameter and length are compared with target diameter and axial extent. Oversize
stock requires nominal-envelope reduction; undersize stock is incompatible with
that nominal round-bar comparison. Equal nominal sizes do not prove finish or
tolerance conformity. Compound parts require containment analysis and therefore
do not use this simple comparison. The 1e-9 mm comparison threshold addresses
numeric noise only, not a manufacturing allowance.

Tube form alone does not establish the target internal channel, wall thickness,
position or side holes. Explicit feature declarations are needed. Plate/preform
and other stock forms are supported through these declarations; general stock
containment or stock-size optimization is not implemented here.

All proposed-scenario outcomes are conditional and the scenario remains
unresolved pending confirmation. Missing material, make/buy or feature state is
reported. Material compatibility, manufacturing feasibility, allowance, finish,
tolerances and stock containment remain unassessed. `declared_feature_accounting`
means the declared feature accounting is available, not manufacturing approval.
Evidence references are retained; their underlying documents are not fetched.

Whole-part conformity cannot coexist with an explicit absent feature. Duplicate
scenario/feature IDs, foreign feature ownership, invalid dimensions and units
raise errors rather than silently overwriting information.

Tests: `python -m pytest tests/test_stock_state_planner.py -q`.
Conveyor replay artifacts are in workspace `outputs/stock-state-planner-20261121`.
They leave all actual stock undeclared and separately test proposed shaft scenarios.
Existing BOM routing, CAD interpretation and machine discovery are unchanged.
