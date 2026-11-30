# Optional CAD process workflow (step 09)

`recommend_processes(parsed, ..., cad_inputs=None)` now accepts an optional
mapping from prepared BOM component IDs to lists of CAD definition entries.
Omitting the argument, passing None or passing an empty mapping preserves the
existing BOM-only behavior and output shape. Components absent from the mapping
continue through the existing description/BOM path.

Each CAD entry requires:

- `adapted_part`: one step 03 adapted definition, including requirements_input.
- `link_reference`: explicit evidence for the component-to-definition mapping.

Optional fields: stock_scenarios (step 04 declarations), checks (step 07
engineering assertions), and sequence_declarations (step 08 declarations).
Do not pass raw STEP, raw interpreter output or a cached reconciled constraint
report as adapted_part. Use the earlier matching and adaptation steps first.

```python
result = recommend_processes(parsed_bom, cad_inputs={
    'RL-002': [{
        'adapted_part': adapted_definition,
        'link_reference': 'CAD/BOM mapping review:RL-002',
        'stock_scenarios': declared_stock_scenarios,
    }]
})
```

The CAD branch adds BOM material, validated explicit part dimensions and explicit
grade fields as source-backed observations. It keeps them part-owned; feature
dimensions remain feature-owned. Component overrides are additional observations,
not last-write-wins replacements. Same-property contradictions remain conflicts.
Grade/strength/condition fields keep their original text. No grade is invented.

Description inference is bypassed for mapped CAD rows. Description text is kept
for display but cannot replace measured CAD dimensions or supply geometry to
this path. Conflicting prose alone is not reconciled into CAD dimensions in this
step. Raw BOM dimension versus feature dimension equivalence is also not guessed.
Canonical properties must match to trigger same-owner/property reconciliation.

The workflow runs steps 05, 07 and 08, then exposes feature-linked candidate
routes and ordered steps. Per-step constraints, face references, rule IDs, setup
IDs and explicit dependency edges are retained. Full capability and sequence
reports are saved under each component's `cad_planning`. Unknown stock produces
no CAD routes and does not fall back to description-generated routes. Blocked
cycles are retained in the diagnostic reports rather than exported as steps.

Multiple CAD definitions attached to one BOM component remain distinct and are
flagged for geometry-variant review. Their candidate sets must not be summed or
assumed interchangeable. No route is selected automatically. Already-finished
stock can have a candidate with no creation steps. Assembly parents require joint
definitions and do not export single-part CAD fabrication routes.

`machine_constraints` is empty for CAD rows: per-feature constraints must not be
collapsed into a single misleading machine envelope. Machine candidates and
energy fields remain empty/unknown. This step does not call machine discovery or
an AI model. Identity/mapping validation errors raise errors instead of silently
dropping CAD input. Caller mapping references are recorded, not independently
authenticated by opening evidence files.

Only process_workflow is connected here. `reconstruct()` and CLI orchestration
are unchanged; their optional CAD integration remains for later plan steps.

Tests: `python -m pytest tests/test_optional_cad_workflow.py -q`.
Workspace replay: `outputs/optional-cad-workflow-20261121`. It compares the full
BOM-only conveyor output against the pre-step09 workflow source and separately
exercises undeclared-stock and synthetic-shaft-stock CAD cases.
