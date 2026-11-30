GIGAFACTORY WORK INSTRCTIONS 2 - CLEAN UPSTREAM SYSTEM
====================================================

Created 2026-11-25 from:
C:\Users\himan\Downloads\Stonair\train test 4\Gigafactory Work Instructions

Purpose
-------
This folder contains the system before the work-instruction programs, so the
work-instruction implementation can be built again from scratch. Existing
application files are copied byte-for-byte. The original project is untouched.

Included
--------
- BOM parsing, descriptions, quantities, units and process reconstruction.
- CAD interpretation/features, CAD-BOM matching and manufacturing CAD handoffs.
- Manufacturing routes, stock planning, machine/brochure discovery and evidence.
- Operation calculations, material/time/energy flowline reporting and costing.
- Shared measurements/contracts, model metering/configuration and knowledge data.
- Upstream tests, examples, requirements, command tools and module documentation.

Intentionally absent
--------------------
- The complete legacy work_instruction package and CAD assembly proposal command.
- Work-instruction tests, assembly-planning fixtures and manual recipe examples.
- All frozen work-instruction architecture/mindmaps and implementation guides.
- Historical generated outputs, model caches, Python environments and Git history.
The architecture remains in the original project's docs directory. The rebuild
now includes new Assembly data contracts and the Planning settings resolver in
work_instruction/. No legacy
work-instruction code or alternative manufacturing runner was copied.

Main workflow boundary
----------------------
run_workflow.py is an exact copy of the original. Its normal upstream paths remain
available. Its help/source still contains optional --assembly-inputs and
--assembly-planning-inputs switches: DO NOT enable them in this clean base because
their work-instruction modules were intentionally omitted. The script was not
rewritten or stripped. The new instruction entry is work_instruction/plan.py.
backend/app/services/assembly_context.py is retained because it belongs to upstream
BOM/process reconstruction, not the removed work_instruction package.

Setup and commands
------------------
Use Python with requirements.txt installed; requirements-cad.txt adds the pinned
CAD kernel, and requirements-dev.txt adds the test requirements. Environments are
not copied. Existing model configuration is retained, but no model/network call
was made to prepare this copy.

PowerShell, from this directory, for upstream processing without a model call:
  $env:STONAIR_DESCRIPTION_MODEL = 'none'
  python run_workflow.py --bom .\EV_Battery_Test_BOM__Rows.xlsx --output .\outputs\first-run

Add --flowline for selected-route material/time/energy processing. Live discovery
is explicitly opt-in with --live. The process-engineering launcher can use
STONAIR_PYTHON when its historical sibling environment is unavailable.

Verification and provenance
---------------------------
COPY_MANIFEST.json records the initial upstream copy and its verification.
New work-instruction implementation progress is recorded separately in
docs/WORK_INSTRUCTION_BUILD_STATUS.json. Any verification limitations describe this copy, not a claim that
the future work-instruction system exists or is tested.

CHECK RESULTS FOR THIS COPY
---------------------------
- 177 copied files verified against source hashes; application code unchanged.
- Main CLI help works without the omitted work_instruction package.
- Upstream regression checks: 922 passed. One Git-history comparison failed
  because its historical Git object is unavailable in a clean-copy context.
- One test was not run because its historical stage-2 output fixture is already
  absent from the source folder. Seven CAD test modules were not run because
  cadquery is not installed in the available test interpreter.
- These tests remain unchanged. See COPY_MANIFEST.json for exact cases and limits.

After installing requirements-dev.txt, a regression command that omits the two
external-resource-dependent cases is:
  python -m pytest -q --deselect=tests/test_route_reader.py::test_stage2_actual --deselect=tests/test_cad_scope_coverage.py::test_bom_only_scope_matches_original_git_source

The CAD tests require requirements-cad.txt. This copy does not include a Python
environment, and the full dependency-installed test suite has not been claimed
as passing.

WORK-INSTRUCTION REBUILD STARTED - 2026-11-25
-------------------------------------------
First program: Assembly data contracts. See docs/WORK_INSTRUCTION_CONTRACTS.txt.
Second program: Planning settings resolver. See docs/PLANNING_SETTINGS_RESOLVER.txt.
The new package provides the complete shared Assembly data contracts boundary
and immutable Planning settings resolution. It includes action/state/checkpoint,
evidence/coverage, recipe/step, illustration/page and scoped-review contracts.
Measurements and unit conversion now has a WI adapter in assembly_measurements.py;
see docs/ASSEMBLY_MEASUREMENTS.txt. The existing shared unit engine is reused.
Part requirements and evidence reconciliation now has a version-bound WI
handoff in assembly_requirements.py; see docs/ASSEMBLY_REQUIREMENTS.txt.
Run records and diagnostic reporting is implemented in run_records.py; see
docs/RUN_RECORDS.txt for its journal, reports and coherent publication service.
Work-instruction workflow is implemented in work_instruction/plan.py, using the
exact mindmap bubble name and the existing contracts/settings/reporting owners.
It coordinates five input modes, owner-bound evidence gates, answers/revisions,
bounded continuation and coherent publication. See docs/WORK_INSTRUCTION_WORKFLOW.txt
for the API, CLI, owner contracts and integration limits. Downstream owner
algorithms are still required for actual CAD-to-instruction generation; absent
owners produce explicit diagnostics. Schema/example indexes are in docs/.
The current executed regression counts are in docs/WORK_INSTRUCTION_BUILD_STATUS.json.
Assembly planning coordinator is implemented in work_instruction/cad_entry.py.
It delegates CAD preparation and requested planning stages under the parent
Work-instruction workflow, with source/runtime/cache checks, geometry handoffs,
context pauses, original-owner questions and compatible checkpoint handling.
See docs/ASSEMBLY_PLANNING_COORDINATOR.txt for the binding API and owner boundaries.
Its scene, engineering and search algorithms still belong to their named bubbles.
Coordinator revision wi-cad-entry-2 enforces current owner readiness verdicts,
versioned joint/group enrichment, initial-state binding for incomplete searches,
and explicit checkpoint-consumption receipts. Reprepare earlier coordinator
reports; regression cases are in tests/test_wi_cad_entry_regressions.py.
Upstream programs and main run_workflow.py are unchanged.

Diagnostic CAD sequence proposals is implemented in
work_instruction/cad_sequence_proposal.py. It produces bounded envelope-removal
order hypotheses, preserves optional scoped solid evidence and unresolved cores,
and requires explicit canonical mapping plus the existing planning gates.
See docs/DIAGNOSTIC_CAD_SEQUENCE_PROPOSALS.txt for inputs, limits and the existing
CAD coordinator binding. It does not generate validated instructions.
