# Project estimation cost — operation-program category

New program: `project_cost_estimator.py`. It consumes reconstructed parts and
selected operation routes, optional CAD stock-sizing masses, and explicit costing
inputs. It is an additional operation-stage calculation, not a replacement for
CAD interpretation, routing, physical calculations or engineering approval.

Connection: CAD/BOM → reconstruction + stock sizing → validated route selection
→ operation cost budgets and rates → project cost estimate.

Workflow: `run_workflow.py --bom BOM.json --cad-inputs CAD_INPUTS.json
--cost-inputs COSTS.json --output OUTPUT` (optionally `--flowline`).
Output: `08_project_cost_estimate.json`, also included in `RUN_SUMMARY.json`.
Without `cost_inputs`, existing workflow behavior/output remains unchanged.

Standalone: `python project_cost_estimator.py --processes 02_reconstructed_processes.json
--cost-inputs COSTS.json --output PROJECT_COST.json`.
Optional `--routes` uses the existing component-to-route-ID format and CAD gates.

Every numeric cost/rate/time input has `value`, `reference`, and `basis`:
`quoted`, `measured` or `assumed`. Currency is one uppercase three-letter code
for the entire request; no currency conversion occurs. See
`examples/project_cost_inputs.json` for a complete illustrative request.

Parts are keyed by BOM component ID. Quantity defaults to a positive integer BOM
quantity or is explicitly overridden. Material is **gross total kg for the whole
part order**, multiplied by material price per kg once. If omitted, the estimator
can use a single definition's CAD `stock_sizing.mass.total_material_kg` only when
its sizing quantity matches the requested quantity. Proposed stock/density are
identified as assumptions. Finished-part mass is never substituted for gross stock.
Multiple definitions and missing stock/density remain unresolved. CAD material
cost can therefore be estimated even while operation coverage remains incomplete;
this never becomes a complete project total without a selected route.

Each selected operation requires a matching `operation_id` budget:

- Machine processing: hours per finished piece × quantity × hourly machine rate.
- Setup: hours per batch × ceil(quantity / batch size) × hourly machine rate.
- Labor: (hours per piece × quantity + setup labor hours × batches) × hourly rate.
- Energy: (kWh per piece × quantity + setup kWh × batches) × price per kWh.
- Tooling: cost per batch × batches.
- Consumables and subcontracting: cost per piece × quantity.

`machine_rate_includes` can contain `labor`, `energy`, `tooling`. Included items
cannot also have a nonzero separate budget. Processing hours exclude setup hours.
Labor hours need not equal machine hours. Zero costs must be explicitly entered,
or a supported inclusion declared; missing costs are not zero.

Project fixed cost can cover declared engineering, transport, inspection or other
one-time expenses not already charged in an operation. Overhead applies to direct
plus fixed costs. Contingency applies to that subtotal plus overhead. The output
contains per-operation lines, per-part direct costs, direct cost per piece, known
subtotals, missing inputs and total project cost. Total is null whenever required
inputs are missing. Decimal arithmetic is used; rounding is for presentation only.

Important boundaries:

- Uploading CAD alone does not establish prices, grade/density, rates, machining
  budgets, setup, fixtures or tooling. Supply these inputs to obtain a total.
- This version consumes explicit time/energy budgets; it does not automatically
  convert incomplete physical-flowline outputs into costing assumptions.
- Source operations are costed, not model-generated suboperations. A budget must
  cover the entire corresponding source operation.
- One route is costed per part, never the sum of competing alternatives. Multiple
  CAD definitions remain blocked by the existing selection contract.
- Yield/rework must be reflected in declared per-finished-piece budgets. No
  empirical reject rate, scrap credit, tax, margin or financing cost is invented.
- Parent/child material transfers must not be entered again as new purchases.
  Missing purchased material or parent operation scope remains partial.
- An `estimated` monetary total is not manufacturing approval or a supplier quote.

Tests: `python -m pytest tests/test_project_cost_estimator.py -q`.
