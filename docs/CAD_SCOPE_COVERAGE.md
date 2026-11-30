# CAD feature and dependency coverage (step 11)

`scope_coverage.component_scope()` retains its original BOM-only behavior. When
`cad_planning` is present, `cad_scope_coverage.py` validates each exported route
against its definition, stock scenario, capability methods and sequence evidence.
`reconstruct()` calls this automatically on the optional CAD path.

The validator checks the entire supplied feature set, feature-owned constraints,
operation count, identity, order, source evidence and dependency handoff. It
rebuilds the sequence from capability methods and saved engineering declarations,
then compares it with the exported sequence and step prerequisites. Unknown
features, conflicts, cycles, missing setup evidence and unresolved capability
checks keep coverage incomplete. Cycles remain visible even when the workflow
suppresses their candidate route.

Features already present in declared stock require their original feature-state
or whole-part conformity reference. They need no invented creation operation.
Every CAD definition needs one complete alternative satisfying both CAD and BOM
scope; partial alternatives cannot be combined into a passing result. Reference
suggestions cannot satisfy CAD coverage. Routes are never selected automatically.

Route `scope_coverage` retains the BOM requirements and adds `bom_scope_status`,
`cad_scope_status` and a `cad` report containing per-feature results and issues.
Component coverage adds definition-level alternatives and diagnostics. Its
`cad_scope_status` is the combined CAD/BOM completeness result for every linked
definition. A route may have CAD coverage while failing a BOM material-state
requirement. The existing uncovered-group summary counts incomplete CAD groups.

Coverage is limited to supplied targets and declared dependencies. It does not
prove that every physical CAD feature was recognized, discover undeclared
engineering dependencies, qualify machines or establish manufacturing feasibility.
No AI, searches, STEP parsing, CLI changes or downstream route selection are added.

Tests: `python -m pytest tests/test_cad_scope_coverage.py -q`.
