# Optional CAD reconstruction (step 10)

`reconstruct(parsed, ..., cad_inputs=None)` now forwards the optional CAD inputs
to step 09 process_workflow. Input format is unchanged from step 09: prepared BOM
component ID to a list of adapted definitions, explicit link references, and
optional stock/check/sequence declarations.

```python
result = reconstruct(parsed_bom, cad_inputs=cad_inputs, prepare_discovery=False)
```

Omitted, None and empty CAD inputs retain the original BOM-only output. Unmapped
components in a mixed request retain their original path. Invalid CAD mappings
fail explicitly. The function does not parse STEP or infer mappings itself.

Mapped components retain CAD candidate routes, feature-owned constraints,
sequence reports, source evidence and geometry variants. Nothing is automatically
selected. Missing stock cannot fall back to a text-matched reference route or a
finished-part phrase in the BOM. Finished stock declared through the structured
path may produce a candidate with no creation operations.

Text/material reference matches for CAD components are retained separately as
`reference_suggestions`, with status `not_eligible_for_cad_route_selection`.
Their lexical score does not establish feature, stock or material applicability.
All such suggestions are held pending validation; this step does not claim to
validate or repair reference methods against CAD. Active `reference_candidates`
are empty on this path, so a washer cannot inherit a text-matched bolt route and
a steel part cannot silently take a reference aluminium-case route. The legacy
BOM-only reference behavior is deliberately unchanged.

With prepare_discovery=True, the function prepares requests but performs no live
search. CAD requests retain definition ID, feature ID, feature constraints, face
references and source evidence. They do not collapse hole/shaft dimensions into
a generic flat envelope. `feature_qualification_status` is not_assessed; the
downstream machine consumer still needs feature-aware qualification. Reference
suggestions do not generate discovery requests.

Step 11 adds feature and dependency coverage for mapped CAD components. See
`CAD_SCOPE_COVERAGE.md`. The BOM-only scope path remains unchanged. CAD scope
is reported as covered or incomplete; unresolved prerequisites do not pass.

Tests: `python -m pytest tests/test_optional_cad_reconstruction.py -q`.
Replay artifacts: workspace `outputs/optional-cad-reconstruction-20261121`.
The replay compares full BOM-only output with the pre-change reconstruction
source, with and without discovery preparation, then exercises 255 CAD links.
No AI, machine searches, reconstruction CLI changes or route selection occur.
