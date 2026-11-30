# Feature-aware capability planner (step 07)

The optional `plan_feature_capabilities` function in
`backend/domain_packs/mechanical/capability_planner.py` connects steps 03–06.
The original `plan_capabilities` and existing BOM workflow remain unchanged.

Inputs:

- One step 03 adapted definition, including original requirements_input.
- `stock_scenarios`: original step 04 scenario declarations, not cached results.
- `material_class` and `material_reference`: explicit material-family declaration
  and evidence reference. No grade is inferred from the family name.
- Optional `checks`, each containing scenario_id, feature_id, rule_id, condition,
  status (passed, failed, unknown) and reference.
- `max_routes`: positive integer, default 32, per stock scenario.

The function reruns step 05 constraint validation and step 04 stock accounting.
Original observations and dimensions remain attached to each candidate method.
It matches feature goal, material family, stock form, hole profile or exterior
form selectors against step 06 rules. Checks cannot override derived stock or
identity conditions. They are scoped to a specific scenario, feature and rule;
duplicate or foreign check references raise errors. Evidence assertions are
recorded, not independently verified by fetching their source documents.

Missing dimensions, contradictory/unresolved constraints, undeclared or proposed
stock, missing stock material, make/buy intent or material-family evidence prevent
composed routes. Unsupported goals/profile/stock combinations remain visible at
feature level. Failed engineering checks reject the affected method. Missing
engineering checks produce conditional candidates with every pending condition
listed; they never become unconditional feasibility claims.

Features already present in stock are recorded as covered without creation
operations. A completely stock-covered target produces a candidate with no
feature methods, not a fabrication route. Unknown stock-feature states prevent
a complete candidate. Multiple available methods are composed as alternatives,
with total combination count and truncation reported. No route is auto-selected.

Outputs retain scenario declarations, per-feature outcomes, rejected methods,
rule IDs, evidence, source faces, dimensions, limitations and pending conditions.
The ordered operations within a method are local rule steps only. The list of
feature methods is not a manufacturing execution order. Setup groups,
cross-feature sequencing and factory scheduling are not computed here.

All candidates retain `manufacturing_feasibility: not_assessed`. Even passed
assertions yield proposed candidates, not production authorization. Material
grade qualification requires a referenced check; a generic family name is
insufficient. The planner does not call AI, search for machines or change the
interpreter. Step 08 will consume these candidate methods for sequencing.

Tests: `python -m pytest tests/test_feature_capability_planner.py -q`.
Saved conveyor replay: workspace `outputs/feature-capability-planner-20261121`.
Actual undeclared conveyor stock produces no routes. Separate synthetic declared
stock scenarios demonstrate conditional shaft and existing-feature behavior.
