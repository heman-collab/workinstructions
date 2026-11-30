# CAD feature adapter (step 03)

`cad_feature_adapter.adapt_matched_cad(cad, matches)` accepts Universal CAD
Interpreter v7 output in mm and step 02 matching output. It adapts each linked
definition once, retains each instance's BOM link and placement, and preserves
unmatched/ambiguous/conflicting links separately. Separately exported definitions
are not assumed identical merely because they match the same BOM row.

`adapt_part(part, source_reference=...)` is the lower-level entry point for a
single interpreter definition. Its caller supplies native millimetre geometry.

Each output definition includes:

- `features`: typed geometric targets, original records, face references, axes,
  recognition reasons and adapter issues. Unsupported or ambiguous roles stay
  unresolved. No manufacturing process is assigned.
- `requirements_input`: observations accepted by the step 01 contract, with
  feature IDs as owners and source file/hash plus field locators as evidence.
- `requirements`: validated and reconciled step 01 output.
- `geometry_context`: bounds, volume, area, face labels, original preliminary
  candidates and coverage. These are context, not extra manufacturing targets.

Feature dimensions are converted from explicit interpreter fields, not inferred
from descriptions or bounding boxes. Shaft diameter and axial extent therefore
remain unchanged by a rotation that changes the bounding box. Each hole keeps
its own diameters and depth. Stepped-hole segments and entrance dimensions retain
their indexed ownership. Signed axial coordinates remain in the original record;
they are not reinterpreted as positive lengths.

Supported geometric targets include through/blind holes, pockets, slots,
rectangular channels, fillets, chamfers, full external cylinders, hex heads,
shoulders and L profiles. Recognition does not establish a manufacturing route:
a channel may already exist in stock and an external cylinder need not be turned.
Trimmed cylindrical patches and revolved geometry descriptions remain unresolved
for routing. Ordinary exterior/support labels do not become operations.

All source feature records are retained. Preliminary cavity candidates are kept
as context, avoiding duplicate targets for already recognized holes. Scalar
measurement conversion uses an explicit allowlist; other geometry parameters
remain in `source_record` for later extensions. Missing essential hole/cylinder
sizes become unresolved observations. Invalid dimensions or face references
withhold that feature's observations and record the reason. `adapted` means the
geometric record was translated, not that all engineering requirements are known.
Completeness remains `not_assessed`.

The adapter checks registry/link consistency but does not independently revalidate
the caller's BOM mapping evidence or recompute geometry. Units other than the v7
millimetre convention are rejected rather than guessed. No interpreter, BOM route
workflow, stock planner, AI model or machine finder is changed or invoked.

Tests:
`python -m pytest tests/test_cad_feature_adapter.py tests/test_routing_requirements.py tests/test_cad_bom_matcher.py -q`

Saved conveyor replay outputs are in workspace folder
`outputs/cad-feature-adapter-20261121`. This replay uses existing geometry and
explicit parts-index mappings; it does not rerun the STEP parser.
