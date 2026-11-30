# Feature-owned constraint validation (step 05)

The existing `validate_constraints(values)` in
`backend/domain_packs/mechanical/process_requirements.py` retains its flat-field
behavior and whitelist. Current process-workflow callers are unchanged.

The new entry point is:

```python
validate_feature_constraints(
    adapted_definition['requirements_input'],
    part_constraints={'material': 'Aluminium 6061-T6', 'strength_grade': '6061-T6'},
    part_constraints_reference='BOM.xlsx:row:2',
)
```

Supply the step 01 input contract or step 03 `requirements_input`, not a previously
reconciled result. The validator rechecks ownership, IDs, values, units and source
evidence. Domain-specific property validation then requires dimensions to have
length units, material/grade fields to have text, and counts, angles, mass, area,
volume and density to have their corresponding quantity kinds. Unknown property
names fail explicitly. Indexed hole diameters, L-profile dimensions and nested
profile/entrance dimensions emitted by the adapter are supported.

Output includes `part_constraints` keyed by property, and `feature_constraints`
keyed first by feature ID and then by property. Each value is the full reconciled
record with status and original evidence. A hole's diameter cannot overwrite
another hole's diameter or the overall part dimensions. Profile segment indices
are preserved. Signed coordinate paths are not treated as positive dimensions.

Optional flat constraints are validated by the existing function, then added as
part-owned declared observations with an explicit source reference. Numeric flat
fields retain their millimetre convention. Same-owner, same-property disagreements
produce conflicts rather than overwriting structured observations. Observations
with different property names are kept distinct; aliases such as `diameter` and
`diameter_mm` are not silently merged. Callers must use consistent property names
when they intend reconciliation.

Material, material_grade, strength_grade and material_condition text is retained.
No material-family reduction, inferred grade, feature-level material inheritance
or suitability conclusion is performed. Missing grade stays missing.

Null, inferred and conflicting values keep their existing statuses. Feature IDs
with no validated observations remain listed in `empty_feature_ids`; their
absence is not a pass. `completeness` remains `not_assessed`. Dimensional validation
does not establish process coverage or manufacturing feasibility.

The structured path lazily imports the root-level `routing_requirements` module;
run from the repository root, with the backend import path as in the existing
test setup. Merely importing the legacy validator does not load CAD interpreters
or the new contract. Workflow integration is reserved for later steps.

Tests: `python -m pytest tests/test_feature_constraints.py -q`.
Saved conveyor validation outputs are in workspace
`outputs/feature-constraints-20261121`. Source material names are preserved and
all adapter constraints are compared against their source records.
