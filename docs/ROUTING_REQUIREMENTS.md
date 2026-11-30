# Routing requirements contract (implementation step 01)

`routing_requirements.build_requirements(payload)` validates one part's observations
and returns a JSON-serializable reconciliation report. It does not generate routes,
match CAD parts, or change the current BOM workflow. Schema version:
`stonair-routing-requirements-1`.

Example input:

```json
{
  "part_id": "RL-002",
  "revision": "A",
  "feature_ids": [],
  "observations": [{
    "observation_id": "cad-diameter",
    "owner_id": "RL-002",
    "property": "diameter",
    "quantity_kind": "length",
    "value": 16,
    "unit": "mm",
    "status": "measured",
    "evidence": [{"source": "cad", "reference": "shaft.step", "locator": "face:3"}]
  }]
}
```

Owners must be the part ID or a declared feature ID. Part revision is retained.
Observation IDs must be unique. Every observation requires a source reference;
the caller is responsible for supplying truthful evidence. This module does not
open the source file or independently verify its contents.

Supported quantity kinds: text, length, mass, count, angle, area, volume, density.
The existing measurement library converts physical values to mm, kg, pieces,
degrees, square/cubic mm and kg/m³. Numeric strings, booleans, invalid units,
nonfinite values and nonpositive physical sizes are rejected. Zero angle is valid.
Counts must be positive integers. Unsupported quantities fail explicitly.

Each owner/property is reconciled independently. All original observations and
evidence remain in the output alongside normalized values. Text equality is exact
after trimming. Numeric comparison allows conversion roundoff only (1e-12 relative
and absolute in canonical units), not a manufacturing tolerance.

Reconciliation states:

- `resolved`: all observations agree and are measured or declared.
- `conflict`: known values disagree or quantity kinds differ. No value is selected.
- `unresolved`: at least one observation explicitly lacks a value. Its basis must
  explain why. Known observations remain visible, without silently overriding it.
- `provisional`: compatible observations include an inference. The inference
  requires a basis and is not promoted to a confirmed value.

Unknown values stay null, never zero. Empty observations are permitted but do not
imply complete engineering requirements: `completeness` is always `not_assessed`.
Feature extraction, stock decisions, semantic material equivalence, source
precedence, coverage and manufacturing sequencing belong to later plan steps.

Test command from the repository root:

```text
python -m pytest tests/test_routing_requirements.py -q
```
