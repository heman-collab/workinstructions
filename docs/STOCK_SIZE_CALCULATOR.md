# Universal geometric stock sizing

`stock_size_calculator.calculate_stock_size(adapted_part, request)` calculates a
solid stock envelope for a valid closed solid of any shape. It does not require
recognition of every machining feature. Open surfaces, invalid solids, missing
bounds and unknown volume return unresolved. Re-adapt older interpreter output
to include validity metadata before sizing.

Supported stock forms:

- `box`: definition-local enclosing bounding box. Supply all six allowances:
  `x_minus`, `x_plus`, `y_minus`, `y_plus`, `z_minus`, `z_plus`.
- `round_bar`: supply `radial`, `start`, `end`. A verified single solid cylinder
  uses its actual diameter/length. Other shapes require local `axis: x|y|z` and
  use a conservative cylinder enclosing their bounding box. Rotations are not
  optimized. The report records which envelope was used.

All allowances are nonnegative `{value, unit}` objects; even zero must be explicit.
No numerical allowance is universally correct for all materials and processes.
These inputs are policy/engineering declarations, not quantities recovered from CAD.
Optional `workholding` uses the same keys and adds to the relevant allowances;
omitted workholding contributes zero extra size but is not evidence of a valid setup.
Dimensions are minimum envelope sizes, not manufacturing approval.

Example request (illustrative values only):

```json
{
  "scenario_id": "shaft-sizing",
  "form": "round_bar",
  "allowances": {
    "radial": {"value": 1, "unit": "mm"},
    "start": {"value": 1, "unit": "mm"},
    "end": {"value": 1, "unit": "mm"}
  },
  "material": "Steel",
  "density": {"value": 7850, "unit": "kg/m**3"},
  "quantity": 1,
  "basis": "Illustrative test policy; grade, density and allowances need confirmation",
  "evidence": [{"source": "engineering", "reference": "test-policy"}]
}
```

For Ø16 × 532 mm this gives Ø18 × 534 mm before availability/tolerance adjustment.
Optional `available_sizes` entries contain `id`, `dimensions` and `minus_tolerance`.
Dimension keys are `x,y,z` for boxes or `diameter,length` for bars. Each value is a
measurement object. Selection minimizes nominal blank volume among supplied sizes
whose dimensions minus declared undersize tolerances meet the minimum. Missing
tolerances remain unverified: nominal size is used. No matching size returns
`no_available_size`; it does not fabricate purchasable stock.

Density is optional and never inferred from material name. When supplied, the
report calculates finished mass, nominal blank mass, theoretical removed mass and
total procurement mass for the explicit quantity. `kerf` requires `cut_count`:
kerf loss is cross-sectional area × kerf × cuts, separate from the blank. Box cuts
are along local z. No bar-length nesting, leftover stock, process yield, hollow
profile sizing, or assembly mass union is inferred.

Use optional `stock_sizing` in an existing CAD workflow entry. Its calculated
scenario is appended to explicitly supplied `stock_scenarios` as **proposed**;
it cannot bypass stock confirmation or CAD coverage gates. The full calculation
appears in `cad_planning[].stock_sizing`. Existing BOM-only behavior is unchanged.
Rectangular stock is handed to the stock planner with width/height/length; geometry
enclosure alone does not establish which internal features already exist in stock.

CLI:
`python stock_size_calculator.py --cad cad.json --request allowances.json --output stock.json`

The CLI applies the policy independently to each definition, without silently
multiplying by assembly instance counts. Use per-definition requests through the
Python/workflow API when policies or quantities differ.

Tests: `python -m pytest tests/test_stock_size_calculator.py -q`.
