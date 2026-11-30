# CAD/BOM matcher (step 02)

Call `match_cad_bom(bom_rows, cad, mappings=None)` from `cad_bom_matcher.py`.
This standalone module does not modify the current workflow or generate routes.

Each normalized BOM row has `row_id`, `part_number`, `revision` (optional),
`name` (optional), `quantity` (positive integer or null), and `reference`.
Row IDs must be unique even if the same part appears in several BOM rows.
Quantities must already be total piece counts for the CAD scope being compared.
Do not supply per-parent quantities from an unexpanded hierarchical BOM. Unknown
counts stay null. Raw spreadsheet strings and non-piece quantities must be
normalized by the caller; this matcher deliberately does not guess their meaning.

`cad` accepts the Universal CAD Interpreter's `parts` and `instances` arrays.
Definitions require `id`; instances require `id` and `part_id` referencing a
definition. Optional `part_number` and `revision` fields establish exact identity.
Geometry, transforms and other interpreter fields remain untouched. A generic
CAD `id` or `name` is not assumed to be a BOM part number.

Explicit mappings have `scope` (`instance` or `definition`), `cad_id`,
`bom_row_id` and a nonempty evidence `reference`. They resolve otherwise ambiguous
identity, but cannot override contradictory known part numbers or revisions.
Conflicting instance/definition mappings remain conflicts. Evidence references
are retained, not independently authenticated by the matcher.

Results contain one matched, unmatched, ambiguous or conflict outcome per CAD
instance. Equal names only suggest candidates, even if a name is unique. Repeated
instances count individually; assembly hierarchy and definition records are not
added again. Duplicate IDs, broken references and invalid mappings raise errors.

Every BOM row has expected and matched instance counts and a balanced, mismatch
or unknown_quantity result. A balanced quantity does not establish revision
agreement: missing revision remains `not_verified`. Multiple matching BOM rows
require an explicit mapping rather than first-match selection. No fuzzy matching
or material/geometry-based identity inference is implemented.

Tests: `python -m pytest tests/test_cad_bom_matcher.py tests/test_routing_requirements.py -q`.
The saved conveyor replay is in `outputs/cad-bom-matcher-20261121` at the workspace
root. It uses explicit source-index mappings and retains missing CAD revision gaps.
