# Optional CAD workflow and route selection (step 12)

`run_workflow.run(..., cad_inputs=None)` accepts the same component-to-CAD-entry
mapping as `reconstruct()`. The CLI accepts `--cad-inputs PATH.json`. Entries
contain adapted CAD definitions, explicit BOM links and optional stock, capability
checks and sequence declarations. This command does not parse STEP or guess links.
Omitted, None and empty mappings retain the BOM-only behavior and artifact format.

CAD runs save `02_cad_route_selection.json` with coverage diagnostics, chosen route
IDs and selection reasons. Route IDs use `component_id:capability_candidates:index`,
matching the existing flowline reader. `--routes` choices cannot bypass coverage.
Selection recomputes coverage from evidence, rather than trusting cached flags.
The default chooses the first fully covered alternative for a single CAD definition.
Missing or incomplete routes remain unselected; reference suggestions cannot be used.

The current flowline contract selects one route per BOM component. A component
linked to multiple CAD definitions therefore remains unselected with reason
`cad_multiple_definitions_require_separate_route_assignment`. This step does not
discard variants or incorrectly multiply one instance's route by the whole BOM quantity.

Selected CAD operations keep their validated feature dimensions, process IDs,
dependencies and source evidence. Process-model decomposition applies only to
BOM-only operations; it cannot rewrite the validated CAD sequence. The existing
flowline serial-material model retains the original dependency list as
`source_dependencies`. Parallel streams and assembly joins remain outside its scope.

Finished-stock routes are recorded in `cad_stock_covered_routes` and do not invent
creation operations. Purchased-supply mass accounting is not calculated for them.
`cad_route_coverage` in the flowline input preserves diagnostics, including blocked
components. CAD coverage is not machine qualification, engineering approval or
complete-product acceptance.

Discovery still explores candidate duties, including incomplete routes, to collect
evidence. It does not authorize their execution. CAD definition/feature constraints
participate in discovery deduplication and are retained in discovery results.
Existing machine evidence acceptance checks remain unchanged.

Tests: `python -m pytest tests/test_cad_workflow_selection.py tests/test_workflow_order.py -q`.
