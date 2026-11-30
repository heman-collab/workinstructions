# Complete work-instruction integration sequence

**86 frozen mindmap nodes. 537 frozen connections. UI integrations are counted separately.**

This replaces the incomplete 59-entry checklist. Every shared program, helper, optional branch, data boundary and feedback path is included. Node numbers are the integration work order, not a new runtime scheduler. The existing instruction and CAD coordinators remain authoritative.

Some frozen nodes are data boundaries rather than executable files; their contract and owner still require integration checks. The frozen manual-worksheet node remains in the 86; extra standalone UI transport work is listed separately.

**Full-graph integration audit complete: 86/86 nodes and 537/537 connections verified.**

For each row: inspect its incoming connections in [INTEGRATION_CONNECTIONS.md](INTEGRATION_CONNECTIONS.md); verify source data and consumer contract; wire missing calls using existing owners; test forward, rejection and relevant feedback behavior; record exact code and test evidence in the JSON ledger; only then mark the row verified and advance. Outgoing connections remain visible and are verified at their target row.

Existing tests and UI fixes remain valid scoped evidence. They do not prove all 537 connections. The exact graph audit starts with unreviewed statuses instead of silently promoting the earlier partial checklist.

| # | Frozen node ID | Program / boundary name | Actual file(s) or contract binding | Role | Incoming / outgoing | Audit status |
|---|---|---|---|---|---|---|
| 1 | wi_contracts | Assembly data contracts | `work_instruction/assembly_contracts.py` | shared_contract | 33 / 16 | verified |
| 2 | module_29 | Measurements and unit conversion | `backend/app/core/measurements.py` | shared_library | 0 / 7 | verified |
| 3 | wi_settings | Planning settings resolver | `work_instruction/planning_settings.py` | shared_library | 3 / 14 | verified |
| 4 | plan_contract | Part requirements and evidence reconciliation | `work_instruction/assembly_requirements.py`; `routing_requirements.py` | shared_contract | 33 / 2 | verified |
| 5 | wi_plan | Work-instruction workflow | `work_instruction/plan.py` | coordinator | 12 / 31 | verified |
| 6 | wi_cad_entry | Assembly planning coordinator | `work_instruction/cad_entry.py` | coordinator | 9 / 27 | verified |
| 7 | cad_source | CAD source files / assembly package | Captured STEP source | input | 0 / 3 | verified |
| 8 | bom | START · BOM spreadsheet | Captured BOM source and explicit quantity bases | input | 0 / 2 | verified |
| 9 | plan_intent | Engineering specifications and constraints | `work_instruction/assembly_contracts.py`; `work_instruction/assembly_requirements.py` | input | 2 / 6 | verified |
| 10 | joining_spec_input | Supplied joining specifications | `work_instruction/welding_input_bridge.py` | input | 0 / 4 | verified |
| 11 | wi_recipe | Manual recipe / authored content | `work_instruction/assembly_contracts.py` | data_handoff | 1 / 5 | verified |
| 12 | wi_manual_editor | Manual assembly worksheet (proposed) | `work_instruction/manual_assembly_worksheet.py`; `work_instruction/manual_assembly_worksheet.html`; `work_instruction/manual_assembly_worksheet.js` | optional_manual_path | 2 / 1 | verified |
| 13 | module_61 | universal_cad_interpreter.py | `universal_cad_interpreter.py` | source_pipeline | 3 / 13 | verified |
| 14 | cad_intake_validation | CAD intake and geometry validation | `cad_intake_validation.py` | source_pipeline | 1 / 2 | verified |
| 15 | cad_native_adapter | Native CAD format adapters | `cad_format_adapters.py` | source_pipeline | 1 / 3 | verified |
| 16 | cad_structure | Assembly structure and part identity | `cad_assembly_structure.py` | source_pipeline | 1 / 4 | verified |
| 17 | cad_metadata | CAD metadata and PMI | `cad_metadata_pmi.py` | source_pipeline | 1 / 4 | verified |
| 18 | module_53 | cad_external_forms.py | `cad_external_forms.py` | interpreter_internal | 3 / 0 | verified |
| 19 | module_54 | cad_hole_recognition.py | `cad_hole_recognition.py` | interpreter_internal | 3 / 0 | verified |
| 20 | module_56 | cad_surface_features.py | `cad_surface_features.py` | interpreter_internal | 3 / 0 | verified |
| 21 | cad_task_parts | 1. Part list and descriptions | `cad_part_catalog.py` | source_pipeline | 2 / 4 | verified |
| 22 | cad_task_features | 3. Part and assembly features | `cad_feature_recognition.py` | source_pipeline | 2 / 7 | verified |
| 23 | cad_output | CAD observation JSON | Source-hashed interpreter observations | data_handoff | 1 / 3 | verified |
| 24 | cad_coverage | Interpretation coverage and evidence | `cad_interpretation_coverage.py` | source_pipeline | 9 / 1 | verified |
| 25 | cad_task_mates | 2. Mating surfaces and constraints | `cad_mating_analysis.py` | native_owner | 3 / 4 | verified |
| 26 | cad_task_fasteners | 4. Fastener identification | `cad_fastener_recognition.py` | native_owner | 4 / 3 | verified |
| 27 | cad_task_properties | 6. Units, dimensions and mass | `cad_physical_properties.py` | native_owner | 3 / 3 | verified |
| 28 | cad_task_fastener_locations | 5. Fastener locations and associations | `cad_fastener_locations.py` | native_owner | 3 / 3 | verified |
| 29 | parse | bom_parser.py | `backend/app/services/bom_parser.py` | native_owner | 2 / 3 | verified |
| 30 | sem | bom_semantics.py | `backend/app/services/bom_semantics.py` | shared_library | 1 / 1 | verified |
| 31 | module_31 | bom_description.py | `backend/app/services/bom_description.py` | shared_library | 0 / 0 | verified |
| 32 | module_32 | bom_measurements.py | `backend/app/services/bom_measurements.py` | shared_library | 0 / 0 | verified |
| 33 | module_39 | measurement_fallback.py | `backend/app/services/measurement_fallback.py` | shared_library | 0 / 0 | verified |
| 34 | ai | description_model.py | `backend/app/services/description_model.py` | optional_helper | 2 / 0 | verified |
| 35 | meter | Model-call metering and cache | `model_metering.py` | optional_helper | 0 / 2 | verified |
| 36 | intake | Standalone BOM intake command | `run_description_understanding.py` | scoped_command | 2 / 2 | verified |
| 37 | parsed | 01_parsed_bom.json | `work_instruction/plan.py` | data_handoff | 0 / 1 | verified |
| 38 | plan_matcher | cad_bom_matcher.py | `work_instruction/cad_bom_matcher.py` | native_owner | 3 / 3 | verified |
| 39 | wi_scene | Planning scene adapter | `work_instruction/assembly_scene_adapter.py` | native_owner | 11 / 7 | verified |
| 40 | ops_context | Operation context normalizer | `operation_context.py` | native_owner | 6 / 3 | verified |
| 41 | workplace_context | Workplace and exposure context | `workplace_context.py` | native_owner | 3 / 4 | verified |
| 42 | handling_context | Handling, tooling and fixture context | `handling_fixture_context.py` | native_owner | 8 / 6 | verified |
| 43 | safety_sources | Safety sources and rule registry | `safety_rule_registry.py` | native_owner | 2 / 2 | verified |
| 44 | cad_osha | Safety applicability and controls | `osha_safety_bridge.py` | native_owner | 9 / 9 | verified |
| 45 | wi_interfaces | Assembly connection query | `work_instruction/assembly_interfaces.py` | native_owner | 14 / 14 | verified |
| 46 | wi_proposals | Joining method proposals | `work_instruction/assembly_joining_proposals.py` | native_owner | 7 / 7 | verified |
| 47 | joining_calculations | Joining engineering calculations | `joining_engineering_calculations.py` | native_owner | 4 / 2 | verified |
| 48 | joining_tooling | Joining tooling requirements | `joining_tooling_requirements.py` | native_owner | 8 / 4 | verified |
| 49 | wi_joint_rules | Joining specification validator | `work_instruction/assembly_joint_rules.py` | native_owner | 13 / 5 | verified |
| 50 | wi_reviewed_joining | Joining specification handoff | `work_instruction/reviewed_joining_bridge.py` | native_owner | 10 / 21 | verified |
| 51 | wi_support_bridge | Base planning input handoff | `work_instruction/joining_support_bridge.py` | native_owner | 4 / 9 | verified |
| 52 | wi_structural | Structural base candidates | `work_instruction/structural_base_planner.py` | native_owner | 4 / 3 | verified |
| 53 | wi_base | Base support and stability | `work_instruction/base_support_planner.py` | native_owner | 9 / 5 | verified |
| 54 | wi_selection | Base selection | `work_instruction/base_selection.py` | native_owner | 9 / 9 | verified |
| 55 | wi_independent | Independent subassembly planning | `work_instruction/subassembly_planner.py` | native_owner | 18 / 16 | verified |
| 56 | wi_independent_graph | Build and mounting dependencies | `work_instruction/subassembly_planner.py`; `work_instruction/assembly_loop.py`; `work_instruction/assembly_precedence.py` | data_handoff | 3 / 5 | verified |
| 57 | wi_geometry_actions | Geometry-based action candidates | `work_instruction/geometry_actions.py` | native_owner | 8 / 7 | verified |
| 58 | wi_loop | Subassembly action compiler | `work_instruction/assembly_loop.py` | native_owner | 5 / 5 | verified |
| 59 | wi_action_plan | Assembly action catalogue | `work_instruction/assembly_action_plan.py` | native_owner | 15 / 15 | verified |
| 60 | wi_prereq_bridge | Base-to-prerequisite handoff | `work_instruction/support_prerequisite_bridge.py` | native_owner | 5 / 9 | verified |
| 61 | wi_precedence | Prerequisite constraints | `work_instruction/assembly_precedence.py` | native_owner | 12 / 5 | verified |
| 62 | wi_state | Assembly state and transitions | `work_instruction/assembly_state.py` | native_owner | 33 / 8 | verified |
| 63 | wi_start | Starting position candidates | `work_instruction/start_position_planner.py` | native_owner | 4 / 4 | verified |
| 64 | wi_motion | Motion and tool-clearance engine | `work_instruction/assembly_motion_validator.py` | native_owner | 12 / 3 | verified |
| 65 | wi_state_motion | State-specific installation checks | `work_instruction/state_motion_bridge.py` | native_owner | 10 / 11 | verified |
| 66 | wi_state_support | State-specific support checks | `work_instruction/state_support_bridge.py` | native_owner | 8 / 10 | verified |
| 67 | wi_attach | Subassembly mounting checks | `work_instruction/state_attachment_motion.py` | native_owner | 6 / 8 | verified |
| 68 | wi_execution | Action validation coordinator | `work_instruction/state_execution_checks.py` | native_owner | 17 / 23 | verified |
| 69 | wi_native | Validation evidence verification | `work_instruction/native_validation_evidence.py` | native_owner | 4 / 4 | verified |
| 70 | wi_sequence | Assembly sequence search | `work_instruction/assembly_sequence_planner.py` | native_owner | 9 / 7 | verified |
| 71 | wi_search_bridge | Search and validation adapter | `work_instruction/cad_sequence_bridge.py` | native_owner | 9 / 18 | verified |
| 72 | wi_independent_gap | Automatic planning handoff — integration gap | `work_instruction/subassembly_planner.py`; `work_instruction/assembly_loop.py`; `work_instruction/assembly_action_plan.py`; `work_instruction/cad_sequence_bridge.py`; `work_instruction/assembly_plan_validation.py` | integration_boundary | 2 / 2 | verified |
| 73 | wi_review | Whole-plan coverage validation | `work_instruction/assembly_plan_validation.py` | native_owner | 9 / 10 | verified |
| 74 | wi_output | CAD instruction content and evidence | `work_instruction/cad_instruction_output.py` | native_owner | 9 / 16 | verified |
| 75 | wi_adapter | Validated plan to instruction recipe | `work_instruction/assembly_recipe_adapter.py` | native_owner | 8 / 9 | verified |
| 76 | wi_illustrations | CAD instruction illustrations | `work_instruction/cad_instruction_illustrations.py` | native_owner | 7 / 2 | verified |
| 77 | wi_generate | Instruction page renderer | `work_instruction/generate.py` | native_owner | 10 / 7 | verified |
| 78 | wi_manual_graph | Manual assembly graph validator | `work_instruction/manual_assembly_graph.py` | optional_manual_path | 2 / 3 | verified |
| 79 | wi_manual_adapter | Manual worksheet to recipe | `work_instruction/manual_assembly_adapter.py` | optional_manual_path | 6 / 3 | verified |
| 80 | wi_manual_service | Manual worksheet edit service | `work_instruction/manual_assembly_service.py` | scoped_command | 2 / 4 | verified |
| 81 | wi_decisions | Review decisions and revisions | `work_instruction/assembly_review.py` | review_feedback | 8 / 6 | verified |
| 82 | wi_run_records | Run records and diagnostic reporting | `run_records.py` | shared_library | 17 / 4 | verified |
| 83 | wi_pages | Instruction output / unresolved diagnostics | Native rendered HTML, JSON and source-bound illustrations | output | 3 / 0 | verified |
| 84 | wi_auto | Diagnostic CAD sequence proposals | `work_instruction/cad_sequence_proposal.py` | native_owner | 4 / 9 | verified |
| 85 | wi_auto_cli | CAD proposal command | `run_cad_assembly_proposal.py` | scoped_command | 1 / 3 | verified |
| 86 | wi_action_motion | Standalone motion study | `work_instruction/action_motion_bridge.py` | native_owner | 2 / 7 | verified |

## Standalone UI integration — outside the 86 / 537 counts

| ID | Connection | Status |
|---|---|---|
| UI-1 | CAD upload -> local HTTP host -> immutable source capture | verified |
| UI-2 | Workflow request -> native coordinator adapter; settings schema and resolver preflight | verified_for_recorded_cases |
| UI-3 | Native missing-input questions -> saved answers -> same-stage resume; explicit reruns create revisions | verified |
| UI-4 | Native results -> stage reports / instruction viewer / downloads | engineering_review_viewer_verified_production_validation_pending |

## Files and evidence

- [INTEGRATION_CONNECTIONS.md](INTEGRATION_CONNECTIONS.md): all 537 exact connection IDs, owners, handoff descriptions and audit status.
- [Machine-readable ledger](docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json): original edge input/output/notes, code evidence, tests and blockers. This is the editable progress record.
- `tools/build_work_instruction_integration_ledger.py`: validates the exact frozen graph and regenerates both readable files while preserving audit evidence.
- [BUILD_STATUS.md](BUILD_STATUS.md): implementation/test history and assembly-specific acceptance limitations.

Graph audit coverage recorded: 86/86 nodes and 537/537 connections verified. This measures the new explicit edge audit, not whether backend programs exist.

## Conveyor factory acceptance

Status: **editable_cad_weld_review_draft_complete_production_validation_blocked**. [Actual run and blockers](docs/CONVEYOR_CAD_WELD_DRAFT_ACCEPTANCE.json). Integration audit counts do not establish factory acceptance or production release.
