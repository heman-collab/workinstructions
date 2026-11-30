# Manufacturing sequence planner (step 08)

`plan_manufacturing_sequences(capability_plan, declarations=None)` in
`manufacturing_sequence_planner.py` consumes the optional step 07 output. It
preserves every supplied scenario and route alternative and never selects one.
The existing BOM workflow is unchanged. No AI, machine search or scheduler runs.

For each candidate it expands feature methods into individual operations, retaining
feature IDs, rule IDs, face evidence, dimensions and limitations. Consecutive
operations within a method retain the rule's local order. Cross-feature order is
established only by explicit engineering prerequisites, not by feature names,
coordinates, arbitrary CAD export order or the order of the input list.

## Declarations

Declarations are scoped to `scenario_id` and `route_id`. Operation references use
`feature_id` and a one-based `operation_index` into that feature method's list.

```json
{
  "scenario_id": "stock-A",
  "route_id": "stock-A:candidate:1",
  "dependency_review_reference": "process-review:revision-A",
  "dependencies": [{
    "before": {"feature_id": "datum-face", "operation_index": 1},
    "after": {"feature_id": "hole", "operation_index": 1},
    "kind": "datum",
    "reason": "Establish datum A before locating the hole",
    "reference": "drawing:datum-A"
  }],
  "setups": [{
    "setup_id": "fixture-1",
    "operations": [
      {"feature_id": "datum-face", "operation_index": 1},
      {"feature_id": "hole", "operation_index": 1}
    ],
    "datum_reference": "drawing:datum-A",
    "workholding_reference": "fixture-sheet:1",
    "orientation_reference": "setup-sheet:orientation-1"
  }]
}
```

Dependency kinds: datum, rough_before_finish, inspection_after_work,
preserve_workholding and engineering. A workholding-preservation edge points
from the operation needing the holding surface to the later operation that
removes it. Each edge requires a reason and evidence reference.

Optional `roles` entries contain an operation reference, a role (roughing,
finishing or inspection) and an evidence reference. Declared roughing precedes
declared finishing for the same feature. The inspection role denotes final
feature inspection and requires an existing `inspect` operation; it follows
that feature's manufacturing operations. Without that role, an in-process inspect
retains its original local position. The planner does not create new passes or
inspection operations. Conflicting role and local-order requirements form a
cycle rather than silently overriding the source method.

## Output and limits

Each route reports ordered_operations, prerequisite_graph with edge reasons,
ready_frontiers, setup_groups, unresolved_requirements and the original route
and declarations. Frontiers show operations whose known prerequisites are met,
not an assertion that simultaneous manufacturing is safe or resource-feasible.
Unconstrained ties use reproducible numeric operation IDs. Their tie-break order
is not an engineering requirement and alternate topological orders are not
enumerated. Setup groups follow the proposed order and preserve separate visits
to the same setup; no fixture-change optimization is claimed.

Missing setup assignment, datum/workholding/orientation references, dependency
review or upstream engineering checks keep the route conditional. A review
reference records a caller's assertion, not independent evidence verification.
The planner does not infer fixture access, tolerances, datums or workholding from
CAD geometry. These are explicit inputs at this stage. Step 07 limitations and
stock questions are retained rather than resolved by ordering the graph.

Cycles block that alternative and produce no executable partial order. The
graph and affected operation IDs remain available for correction. Unknown
operation endpoints, duplicate assignments, invalid coverage and unsupported
input schemas raise validation errors. Other valid alternatives remain intact.

`proposed_order` means the supplied prerequisites can be ordered and declarations
are present, not verified manufacturing feasibility. Fully stock-covered routes
have no creation operations. All routes retain manufacturing_feasibility as
not_assessed; factory scheduling is not computed.

Tests: `python -m pytest tests/test_manufacturing_sequence_planner.py -q`.
Workspace replay artifacts: `outputs/manufacturing-sequence-planner-20261121`.
