# CAD-to-work-instruction integration status

Updated: 2026-11-29

## Editable CAD weld draft continuation — 2026-11-29

Continued revision 12b962342d9a415aa857444d3792fd3b from retained CAD and BOM reports. Executed the previously disabled contact analysis on nine verified solids (36 part pairs, bounded by 28,176 face pairs), obtaining ten proposed contact-based weld joints. Native geometry action scopes, computational limits and source orientation now have backend producers. The native sequence proposal and readable draft expansion produced nine positioning steps and ten proposed weld steps. No CAD intake or physical-property stage restarted.

The standalone Work Instructions tab exposes a joint editor for nominal size, length, side, notes and rejection. Saving updates HTML/JSON on the same revision, preserves CAD identities and history, rejects stale edits, and does not rerun CAD. Tooling, support and safety remain blank. Fixed an asynchronous stale-question popup when changing revisions. The idle backend was reloaded with these changes.

This completes the CAD welding **review-draft** path, not the full production-validation pipeline. Contact pairs are not approved weld seams; joint procedure, length/side, size basis, physical feasibility and inspection remain unresolved. Native production search/coverage/recipe/render completion is not claimed. The 86-node/537-connection architecture audit is unchanged. See [execution evidence](docs/CONVEYOR_CAD_WELD_DRAFT_ACCEPTANCE.json) and [editor persistence checks](docs/CONVEYOR_WELD_EDITOR_ACCEPTANCE.json).

Validation: 58 distinct affected tests passed, including native runtime/render wiring and same-stage answer continuation. Isolated save/reopen checks verified edited size/length/side, rejected-joint removal, stale-edit rejection and unchanged sequence bytes. Live browser checks passed at 1280px and 390px, including ten editable joints, no stale popup, readable output and all 57 requested blank cells. Verified all 17 original report hashes unchanged.

## Conveyor weld declaration and retained-stage continuation — 2026-11-29

Generated a new nine-step engineering-review draft from retained source reports. Recorded the user declaration of a 0.25-inch (6.35 mm nominal) fillet weld. Tooling, support and safety cells are blank as requested; they remain deferred and unvalidated. Original source/report hashes were checked and retained; CAD intake, feature recognition, mating and physical-property analyses were not restarted.

Fixed the false live-geometry rejection caused solely by side-opening inventory order. All nine solids now load. Connected the previously confirmed exact CAD-name/BOM associations and assembly quantity scope: nine mappings matched and nine quantity rows balanced. Re-executed scene, connection, joining-proposal and native sequence owners from saved inputs. Early missing-field checks avoid repeatedly replaying large connection snapshots for known blocked stages.

The complete validated pipeline has NOT finished: joint-specific weld locations/procedure, action scopes/policy and deferred support/tooling/workplace/safety prerequisites block native search, coverage, recipe conversion, illustrations and validated rendering. The separate review renderer produced the readable draft; no approval or successful engineering checks were fabricated. No new waiting UI run was started.

Verification: 35 scene/registry/review/checkpoint tests, 43 tooling/runtime/live-answer/preflight tests four confirmed-mapping tests and seven ledger tests passed (89 distinct tests). The stale synthetic scene fixture was rebuilt through native owners. Browser checks cover the weld declaration, all 27 blank cells and desktop/mobile layout. See [actual continuation results](docs/CONVEYOR_WELD_CONTINUATION_ACCEPTANCE.json) and [review draft](outputs/conveyor-welding-review/instructions.html). The 86-node/537-connection audit counts remain distinct from this incomplete production execution.

## Conveyor readable review draft completed — 2026-11-29

Generated nine CAD-derived candidate steps from revision 12b962342d9a415aa857444d3792fd3b using the original native proposal owner and retained reports. No completed CAD analysis was restarted. HTML and JSON are saved in outputs/conveyor-review-draft and served by the standalone UI. Includes CAD names, source reference positions, a measured-envelope layout and explicit unresolved engineering facts. The obsolete waiting worker was safely stopped after publication and the backend reloaded; no replacement run was started.

Fixed repeated no-documents popups, the missing review-viewer path, unnecessary identical coverage replays, loss of review artifacts during unrelated production-context invalidation, nondeterministic scene diagnostic ordering across processes, and the inappropriate requirement for live solid geometry in envelope-only review proposals. Coverage reuse binds exact result references, original bytes, package graph and current owner/engine stamps; changed evidence revalidates. Legacy scene message order is accepted only when all messages and all other scene facts still match. No solid verification or production release gate was weakened.

Validation: 101 affected regression tests passed; 36 focused scene/bridge/render/cache tests passed. Actual conveyor HTML passed live UI open/download/print and desktop/mobile checks. See docs/CONVEYOR_REVIEW_DRAFT_ACCEPTANCE.json. The tracker remains exactly 86 nodes and 537 connections; diagnostic draft completion is separate from factory acceptance. Genuine remaining production blockers: unverified FR-RAIL2 live solid geometry, unresolved CAD/BOM association evidence, disabled mating pair checks in saved inputs, and missing joining/torque/tooling/support/workplace/safety/acceptance requirements.

## Resolved standalone diagnostic search policy — 2026-11-29

The missing search.travel_bound / search.time_budget configuration is fixed for newly started standalone workflows. Absent values are filled before the immutable input/settings snapshot is captured: twice the union CAD world-bounds diagonal (minimum 1 mm), and 30 seconds. When reliable world bounds are unavailable, a documented 1000 mm computational exploration cap is used. These are computational limits only, never physical clearance or execution approval. Explicit project overrides, including disabled or unset selections, are preserved.

Each generated policy retains the original settings and source-report digest in a versioned search-policy.json; the resolved settings bind this policy as their source. Paused-run inputs still cannot silently mutate the captured global settings. Safely stopped legacy revision 55a2fdf5110e417bb9d952843c5b1e33, restarted the backend and launched revision 12b962342d9a415aa857444d3792fd3b from saved answers. Removed only previously generated internal connection/proposal input records so the repaired dispatchers regenerate them against the new snapshot.

Verification: 17 affected search-default, live-answer, transport and proposal-bridge tests passed. The live backend captured a 2961.17814391502 mm exploration bound and 30-second budget; native resolved_policy accepts them. All other prepared saved inputs matched after activation, the previous run is stopped, and the updated run is running. Evidence: docs/search_defaults_verification.json. This resolves the previous backend policy blocker; it does not claim factory acceptance or validated instruction generation.

## CAD proposal input bridge — 2026-11-29

Added a source-checked bridge for wi_auto frame, envelopes, unit hypotheses and connection references/payloads. It uses the retained physical-property world envelopes, verifies catalogue and placement identity, retains missing bounds explicitly, and treats singleton physical occurrences only as diagnostic hypotheses. No base, subassembly approval or engineering acceptance is inferred. Current source provenance is bound through a separate diagnostic model view without altering the original scene model.

Validation: 70 proposal/bridge tests passed, including a real native proposal from derived inputs, exact measured box retention, unit inventory partition and rejection of foreign connection scenes. Repaired live revision 55a2fdf5110e417bb9d952843c5b1e33 with nine measured envelopes and its original world frame using the same-stage answer mechanism. Completed stages were not restarted. The previous missing four fields are resolved.

Remaining backend configuration blocker: search.travel_bound and search.time_budget are unset in the retained global settings snapshot. The native proposal validator now specifically reports search.travel_bound. These are displayed as backend search-configuration issues, not requests for operator-entered CAD records. No completed proposal or validated instruction result is claimed. Permanent bridge code loads on the next normal server start; the current run has already received the retained-data inputs.

## System-owned questions and live connection repair — 2026-11-29

Root causes: the standalone dispatcher omitted native connection query construction; the generic popup expanded entire required request schemas when an internal reference failed. This exposed scene, settings snapshot, query IDs and occurrence IDs as user inputs. Placeholder text was then stored as actual IDs, and an invalid CAD intake record was offered as a settings source.

Added deterministic, bounded pair-query construction from exact scene occurrences/world frame (nine conveyor occurrences, 36 pairs). Corrected connection request context to exclude the derived coverage summary, whose refreshed revision conflicts with the earlier coverage retained by native CAD results. Original geometry and settings validators remain active. Schema metadata identifies bound input fields; the UI removes broad required-schema fallback, hides internal records and marks technical dependency failures as backend issues.

Repaired the affected live revision through its existing scoped answer endpoint: removed fabricated scene/settings inputs, replaced placeholder queries with 36 exact CAD queries, and bound the corrected context to the live immutable source records. The connection owner completed with a retained report, without replaying completed stages or restarting the process. Evidence: `docs/system_fields_visual_check/live-repair.json`. Browser checks confirm no internal connection fields and no placeholder submission.

Genuine remaining blocker: `wi_auto` is missing dispatcher-supplied `frame_id`, `envelopes`, `units`, and `interfaces`. These are now explained as a backend integration gap, not questions to the operator. No validated instructions or engineering acceptance are claimed. Permanent backend changes load on the next normal backend restart; the live connection repair has already taken effect. The 86/537 architecture counts are unchanged; this operational gap remains open.

## Optional reference documents — 2026-11-29

Operations now offers “No documents available — generate from CAD and BOM” and “I have reference documents (optional)”. The no-document choice persists as `owners.ops_context.request.reference_documents = unavailable_generate`; no fabricated procedure, source, or engineering values are inserted. Hidden document/declaration fields are not required for this choice. Existing supplied facts remain intact.

The runtime records an auditable operation-generation request and dispatches the existing CAD sequence proposal owner (`wi_auto`). It does not repeatedly wait for the unavailable procedure. The operation context remains unresolved when facts are absent; diagnostic geometry proposals are not accepted operation plans or validated instructions. The proposal owner's required geometry/engineering inputs and the later safety/validation gates remain enforced.

Updated exported operation schemas. Optional-document browser acceptance passed with same-revision persistence, absent fabricated declarations and preserved inputs. Backend/operation-context suite: 91 tests passed. Evidence: `docs/optional_documents_visual_check/browser-check.json`. Current live-worker activation requires a restart; the user's choice is pending.

## Resume the waiting program — 2026-11-29

Standalone native owner calls and context-owner bindings now retain their live call stack and upstream products when they report missing information. The process becomes `waiting_for_input`. Submit answers writes a separate immutable, hashed answer package, records its owner and time, and wakes that same revision to retry only the blocked owner. No new revision or executor job is created. Invalid answers return to the input wait; Stop wakes the wait safely. Resume cannot bypass required inputs.

Only the waiting owner's inputs may change through this endpoint. Changes to completed-stage inputs require an explicit rerun. The initial input package remains unchanged; answer packages are separate source records. Completed progress is retained. The previous answer-triggered queue path is rejected, including calls from an old browser tab. The popup uses “Submit answers and continue” and distinguishes input waiting from ordinary process pause.

Validation: 26 affected tests passed, including real STEP intake reaching a missing-input checkpoint, retained upstream products, no downstream execution before answers, same revision/input persistence, invalid-answer re-prompt, stop behavior, native-runtime regression and HTTP transport. Browser evidence: `docs/live_stage_resume_visual_check/browser-check.json`.

Limits: this is live in-process continuation, not deserialization of arbitrary native state after a server crash. A stopped, completed or legacy run cannot be resumed in place. Source import failures, final coordinator blockers and questions with no editable native binding remain explicit blockers rather than invented answers. CLI diagnostic runs retain their noninteractive behavior.

Activation: user authorized a one-time transition from legacy runs using the latest saved answer package, captured in `outputs/live-resume-transition.json`. All legacy workers reached stopped before the backend restart. Activated one updated run, `c22ee736c7484ed98f61186ba7bebf79`, parented to the latest saved-answer revision. Verified the editable input package is identical after transition. Activation evidence: `docs/live_stage_resume_visual_check/activation.json`. The 86-node / 537-connection audit counts and engineering acceptance status are unchanged by this runtime change.

## Submitted answers and clearer question navigation — 2026-11-29

Submit answers now captures an immutable backend revision immediately. During an active parent run it queues behind the single worker; duplicate queued submissions are rejected. Save draft remains browser-only and is explicitly separate. Backend tests verify durable values, unchanged parent inputs and sequential execution. Twelve affected backend tests passed; the running-popup browser check verified exact settings saved through HTTP while the parent remains active.

Replaced visible unknown checkboxes with explicit Answer this question / clear actions, added task-specific questions and examples for workplace, operations, handling and safety fields, grouped sections into expandable panels, removed redundant nullable record layers, and replaced module_61 in source choices with Imported assembly geometry. Native record identities and validation remain intact; review-only questions remain labeled. General form browser checks cover expansion, plain labels, unknown omission and exact date submission.

User authorized safe stop of the active conveyor run. It reached stopped before the UI backend was restarted to activate submission. Inputs and partial reports were retained. No engineering acceptance claim is made by this UI change.

## General clear-question forms — 2026-11-29

Extended the popup beyond mating. Missing fields are discovered from each native owner's request schema and presented as plain-language questions with text/number/date/Yes-No/choice/list/record controls. Common operation, workplace, handling, safety, mapping and evidence fields have specific wording. Unknown answers are explicit and omitted; nested records expand only when the user chooses to supply them. Numeric ranges and units are displayed, and date/time values retain timezone semantics. The popup never asks for JSON editing.

Supported values are written into the exact owner request field while preserving unrelated inputs, BOM capture and revision lineage. General forms can submit without mating questions. Unbound native questions still receive typed answer fields but are clearly review-only; saving those answers does not launch an unchanged run or assert acceptance. An absent editable binding is not silently replaced by a guessed native record. Input-source record selectors preserve original reference semantics and do not grant verification.

New questions refresh the form without losing existing drafts. The same clear-question rule applies to Codex-assisted work: ask the actual missing fact with units or choices, never just relay “Supply settings” or require JSON as the ordinary answer interface.

Chromium checks passed for a real non-mating workplace date submission, timezone conversion, boolean/choice/numeric/list controls, range rejection, omitted unknowns, original inputs/BOM preservation, the mating/manual regressions, and running-workflow partial drafts/new questions. Evidence: `docs/general_questions_visual_check/browser-check.json`, `docs/mating_fields_visual_check/browser-check.json`, `docs/running_questions_visual_check/browser-check.json`. The live update is static and requires a browser refresh; no worker restart is needed.

## Simple mating-analysis questions

Replaced the popup JSON editor with labeled numeric mating fields, units and plain-language explanations. The form opens automatically for missing mating settings and asks for contact gap, nearby distance, angular difference, axis offset, radial clearance, tolerated overlap volume and minimum overlap length. Part-pair, face-pair and saved-finding limits appear in a separate analysis-limits section. Engineering values start blank; only the native `max_records=100000` default is prefilled.

The form builds `owners.cad_task_mates.request.settings`, preserving unrelated input declarations, the captured BOM and parent revision. It checks required fields, finite values, whole-number limits, nonnegative/positive bounds, angle below 10 degrees and proximity at least contact tolerance. Active runs permit partial answer drafts; completed runs require a full settings object before submission. Other question types have clearer prompts and plain-text notes retained locally for engineering review; those notes are explicitly not converted into validated owner inputs.

Chromium form acceptance passed for all ten fields, absence of a popup JSON editor, native defaults, invalid-value rejection, draft restoration, exact settings submission and source/BOM preservation. Running-workflow tests passed for partial drafts and later questions without lost edits. Three backend question tests passed. Evidence: `docs/mating_fields_visual_check/browser-check.json` and `docs/running_questions_visual_check/browser-check.json`. Native engineering validators remain unchanged. The static UI update requires only a browser refresh, not a server restart.

## Immediate missing-input popup correction

Removed the completed-run restriction that hid the question popup during a running workflow. The UI now prompts when a stage first reports `needs_information`, including a native missing-input result carried by `reported`. New gaps prompt again; unchanged polling does not. The open dialog refreshes new questions without discarding typed input. During active work, answers can be prepared and saved locally; concurrent reruns remain blocked. Completion enables submission as a new parent-linked revision.

Verified with real Chromium against an isolated running HTTP fixture: early popup, editable/saved answers, no concurrent rerun, defer/reopen, later-gap refresh and preserved edits. Evidence: `docs/running_questions_visual_check/browser-check.json`. Completed-workflow popup regression and three backend question tests also passed. No server restart or interruption of the user's running workflow is required; reload the page to fetch the updated JavaScript.

## Process monitor, progress and controls

Added a responsive side panel for CAD imports and native planning revisions: completed-work percentage, current program, Pause/Resume, Stop, Rerun and View result. Duplicate import submission is disabled while another import remains active. Pending pause/stop states remain visible until a native operation reaches a safe checkpoint.

Backend controls use thread-safe cooperative checkpoints. CAD progress is observed at native component boundaries by a worker-thread observer; the original interpreter bytes and provenance fingerprint are unchanged. Workflow checkpoints use original owner progress events, including coverage revalidation. Stopped workflows retract current instruction aliases and retain partial reports. Rerun creates a new job/revision, retaining the source/BOM and parent lineage. Interrupted/paused workers are recovered as interrupted after restart; shutdown wakes paused workers rather than hanging indefinitely.

Percentage reflects completed components or stage outcomes, not elapsed time or validated engineering completeness. A diagnostic result may finish at 100% with unresolved inputs. Individual native geometry/solver calls are not forcibly interrupted mid-operation. Controls cover CAD import and native planning workers; authored manual generation retains its existing synchronous form flow.

Real HTTP/Chromium acceptance passed for active program display, paused progress remaining fixed, resume, stop below 100%, new-job rerun, retained old stopped records, mobile layout and no browser errors. Evidence: `docs/process_controls_visual_check/browser-check.json` and inspected mobile screenshot. The missing-input popup browser regression also passed with the new layout. A stale-example regression initially exposed the cost of editing the fingerprinted interpreter; progress tracking was moved to the standalone observer and the exact original interpreter restored, preserving the existing evidence rules.

Final verification: 36 distinct affected Python cases passed (12 interpreter, seven runtime, five controls/observer, three questions, two fresh-upload/recovery, seven ledger), with overlapping control/ledger reruns excluded. The live server was restarted only after confirming no active jobs; HTTP 200, the new process panel and both saved ready assemblies were verified. Frozen mindmap, `run_workflow.py` and the original CAD interpreter hashes are unchanged.

## Missing-input questions in Codex and standalone UI

The user requested that missing facts be asked in Codex during assisted work and in a popup during direct standalone use. Codex questions are asked in chat; standalone operation requires no Codex connection.

Implemented an automatic, accessible missing-input dialog for completed native runs with unresolved questions or stage inputs. It retains the original question wording, revision/source binding and expected type/unit, includes scene mapping findings, and also catches native `needs_information` results whose transport status is `reported`. Users can defer, reopen, edit their saved engineering-input JSON inside the popup and submit a new parent-linked revision with the captured BOM. Draft edits persist locally per exact revision. Invalid JSON stays in the dialog; original results and unresolved gates remain unchanged. Manual-draft missing fields also open the popup and return the user to the authoring form.

Fixed a transport gap: `Store.run_workflow` now retains native `information` exchanges in saved revision data. The revision-scoped `/questions` endpoint also reads original reports, including older revisions. A popup appears once per completed revision per page session, avoiding repeated interruptions from polling. Inputs are still supplied through the existing engineering JSON interface; no free-text answer is promoted into an approved engineering record.

Real Chromium acceptance passed for automatic display, escaped source text, defer/reopen, mobile layout, input restoration, invalid input rejection, captured BOM and parent preservation, no false resolution, manual-draft prompts and no browser exceptions. Evidence: `docs/question_popup_visual_check/browser-check.json` and inspected mobile screenshot. All 14 backend question-scope/transport and native owner-question tests passed, plus the fresh-upload diagnostic-publication regression (15 distinct Python cases). JavaScript syntax and the final seven ledger checks passed.

User confirmation received in Codex: match each BOM CAD part ID to its identically named STEP part, with quantity one for this single nine-part assembly. The exact answer, nine occurrence/row mappings and source hashes are saved in `docs/CONVEYOR_MAPPING_CONFIRMATION.json`. Status: user-confirmed, pending application and native rerun; the prior blocked factory acceptance result is unchanged.

## Latest conveyor factory acceptance — 2026-11-28

**Acceptance blocked: missing engineering inputs. Diagnostic publication completed.** A fresh actual conveyor STEP upload, matching BOM capture and latest supplied material declarations ran through the standalone Store and native coordinators to completion. This was a software acceptance run, without browser automation or a physical factory trial. Evidence: [acceptance result](docs/conveyor_factory_acceptance/acceptance-result.json). Reproducible driver: `tools/run_conveyor_factory_acceptance.py`.

Job `f9b3e92d89d74ac68646c302bb526690`, revision `45746a3cee50488a9f4fadcf01655364`. Original reports and committed publication are retained under `outputs/conveyor-factory-acceptance` in that job/revision directory. Source hashes match the recorded STEP, BOM and declaration baselines. Nine definitions/occurrences imported, nine BOM rows were prepared with their supplied per-assembly quantity basis, and all nine source-bound requirement requests reached the scene coordinator handoff.

The final status is `needs_information`: requested validated draft blocked, produced profile diagnostic, publication complete, document integrity passed, search not run, coverage not checked, review pending, release authorization false. Every committed publication file was checked against its recorded byte count and SHA-256. No mutable `instructions.html` or `instructions.json` alias exists. The publication's named instruction artifacts contain diagnostic output; they are not a validated work instruction.

### Confirmed blockers and owning interfaces

- **CAD/BOM mapping and quantity scope (`plan_matcher` -> `wi_scene`):** all nine retained CAD occurrences and nine BOM rows are unmatched. The workbook supplies `CAD part ID` labels, not native product-identity fields; the input package contains no explicit `identity_declarations`, `associations` or `quantity_scopes`. The existing matcher accepts these through `owners.plan_matcher.request`. Preserve the source labels and supply reviewed exact occurrence/row associations and quantity scope for the retained CAD population. BOM preparation succeeded; the scene cannot treat labels as established product identities or assume population totals from per-assembly quantities. Detailed occurrence IDs and native findings are in the acceptance result's `scene_availability`.
- **Mating analysis (`cad_task_mates`):** supply native `MatingSettings` through `owners.cad_task_mates.request.settings`: contact/proximity/axis/angular tolerances, radial clearance, penetration-volume tolerance, minimum overlap and pair budgets. General planning settings do not contain these engineering tolerances. Fastener locations wait on this input.
- **Operations (`ops_context`):** normalization returned `needs_information` because no operations were supplied. A reported native result is not readiness. Supply source-bound operation declarations or qualifying reviewed joining/catalogue inputs through the existing interface.
- **Workplace and handling:** supply the effective date, workplace scope, providers/records and inputs, plus the handling task and evidence to their existing request schemas.
- **Safety registry/applicability:** supply the effective date, declared scope, sources/rules and applicable operation/workplace/registry context. Missing safety applicability cannot become a passing review.

The existing welding proposal still requires reviewed joint scopes and applicable procedure evidence. It was not promoted into a qualified procedure or silently added as resolved input. Joining, sequence search, physical validation, coverage, illustrations and rendering remain gated in this actual run; their prior fixture tests do not establish conveyor acceptance.

No integration exception or broken backend interface was observed on the executed path, so native acceptance criteria were not changed. The tracker generator now preserves a separate `factory_acceptance` record across regeneration and links the exact result from the sequence tracker. The integration audit remains **86/86 nodes and 537/537 connections**; factory acceptance remains blocked.

Verification this turn: **11 distinct affected tests passed** (three actual welding-declaration checks, seven ledger checks, one real fresh-upload diagnostic-publication regression). Repeated ledger runs are excluded from that count. The actual conveyor run additionally passed source capture, nine-occurrence import, BOM preparation, requirement retention, publication integrity, no-current-instruction and no-release checks. Frozen mindmap and `run_workflow.py` hashes remain unchanged. Native source revalidation made this run take approximately 21 minutes; that is an observed performance limitation, not an acceptance pass.

## Integration sequence

The complete frozen-architecture checklist is [INTEGRATION_SEQUENCE.md](INTEGRATION_SEQUENCE.md): **86/86 nodes and all 537/537 connections verified** in [INTEGRATION_CONNECTIONS.md](INTEGRATION_CONNECTIONS.md). The requested remaining nodes **70–86** and their **108 incoming connections** are complete. Standalone UI integration is separate. The dated entries below retain earlier checkpoints; the latest entry and machine-readable ledger are authoritative. This is integration audit completion; assembly-specific engineering acceptance and production release remain separate gates. The earlier 59-entry checklist is superseded.

1. Confirm the frozen architecture location and inventory the existing upload, workflow, and instruction-viewer connections.
2. Verify CAD/BOM capture and the UI-to-native-workflow request boundary; repair the next missing connection with focused integration tests.
3. Connect missing engineering-input and revision handoffs through the existing owner APIs, preserving source hashes, evidence references, versions, and validation gates.
4. Verify native recipe/render/publication results reach the viewer with accurate statuses and explicit missing-capability reporting.
5. Exercise the affected integration path, fix failures, and record remaining genuine blockers and exact test results here.

## Current findings

- Existing UI: work_instruction/standalone_assets; HTTP host: work_instruction/standalone.py.
- Existing workflow adapters: work_instruction/workflow_runtime.py and workflow_bindings.py.
- CAD/BOM upload, workflow submission, stage reports and instruction rendering already existed. The missing saved-input correction handoff is implemented; verification scopes and remaining engineering gates are recorded below.
- The requested docs/Full_Process_Mindmap.html is absent. The user confirmed the root-level Full_Process_Mindmap.html as the frozen architecture; its SHA-256 matches the recorded baseline.
- Existing documentation says a fully engineered CAD-to-validated-publication acceptance run has not passed. Missing engineering facts must remain explicit.

## Constraints

Do not change either mindmap or run_workflow.py. Reuse existing business logic and owner validation. Inspect only the current integration path; run affected tests only.

## Verification

Affected Python integration suite: **29 passed in 72.24 seconds**.

Command: `.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/test_wi_standalone_workflow.py tests/test_wi_standalone.py tests/test_wi_workflow_runtime.py`

The first sandboxed baseline had 11 passes and one localhost socket permission failure (WinError 10013). The complete affected suite passed with localhost access; this was an environment restriction, not a waived application failure.

JavaScript syntax check passed. Chromium acceptance passed for a newly uploaded one-part QA STEP, including native diagnostic publication, report downloads, input reopening/editing, invalid JSON rejection, reload persistence, new revision lineage, unchanged historical revision, and mobile layout. Evidence: docs/integration_revision_visual_check/browser-check.json and PNGs.

The user-selected conveyor STEP imported successfully (9 definitions, 9 instances). Its first native run completed with needs_information: diagnostic publication complete, requested validated instruction blocked, no instruction artifact, no production release. Exact source and blockers: docs/integration_conveyor_visual_check/acceptance-result.json.

The full browser driver verified the new upload, native diagnostics, report/connection downloads, missing-input display, editable input download, input reopening, invalid JSON rejection, browser reload and a new linked revision. Its original 180-second second-run wait expired while native analysis continued. The test limit is now 900 seconds (matching its first-run limit); a completion-only browser mode is following the already submitted revision without repeating native work.

## Implemented missing connection: saved native revision -> editable input -> fresh workflow revision

- Added assembly-scoped input retrieval and a portable input download with the host-owned BOM path removed.
- Restored the captured BOM by upload identity and byte hash, including compatible lookup for older revisions. Source/evidence declarations and quantity bases are retained exactly.
- Added an engineering JSON editor, browser draft persistence per assembly, and Revise these inputs in the existing two-tab UI. Invalid JSON blocks submission instead of falling back to empty inputs.
- New submissions retain parent_revision_id, BOM upload identity and an input SHA-256. The worker rejects changed input bytes before invoking the existing workflow.
- Each submission captures fresh immutable sources and calls the existing native coordinator. No validation passes, engineering facts, review approvals or checkpoint reuse are synthesized.
- Extended focused HTTP integration and real Chromium tests; documented the new interaction in docs/NATIVE_WORKFLOW_APP.txt and docs/WORKFLOW_CONNECTIONS.txt.

## Protected files

- Full_Process_Mindmap.html: eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f
- run_workflow.py: 62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6

## Acceptance input and remaining gate

User selected: C:/Users/himan/Downloads/Stonair/CAD/Roller conveyor/Rev. 1A/Creo/step/assyconveyora_asm.stp

Source SHA-256: 51fa2b080275b3e21c83b29fc772c10249c89181f2703ee9ecd571f9a854ab72

Matching Conveyor_A_Mechanical_BOM.xlsx was supplied on 2026-11-28 and now passes native preparation: nine rows, one assembly, source hash bfba89683dc18d9963542bbc4e0f2b9e40b277687fa20aa885d580ca3fe8a203. The source workbook leaves materials unspecified; subsequent user aluminum declarations are captured separately with provenance. Revision B and 255-part files remain excluded. A fully validated instruction requires source-bound engineering facts and native gate completion; missing facts remain genuine blockers, not an integration success claim.

## Actual conveyor gate result

- BOM preparation: matching BOM and explicit quantity basis.
- Mating analysis: supplied settings.
- Operations: inputs and engineering declarations.
- Workplace: effective date, scope, inputs, providers and records.
- Safety rules: effective date, declared scope, inputs, sources and rules.
- Coordinator: validated_planning_draft cannot complete with the current owner results; diagnostic output remains explicit.

Initial QA job: dbd681c7f5174befb4e9024bd7afabd3
Initial native revision: b95ca5ee5b6c40938daf08defdffd402
Linked browser-submitted revision: a962c1b24604456387d5107b9f9689d3 (completion verification passed).

Conveyor saved-revision completion browser check passed: docs/integration_conveyor_visual_check/saved-revision-check.json. Both native revisions completed as needs_information; the original input hash and parent lineage were preserved. The full driver initially timed out on its second-run wait, then the completion-only browser check verified the same saved run without starting another native run.

## Coverage correction and exact audit baseline

The initial 59-entry list covered only selected execution handoffs and incorrectly mixed standalone UI work into that count. It omitted shared/helper/conditional/data nodes from the numbered checklist. The replacement covers every exact frozen node ID once and every exact connection ID once, including feedback and dependency edges.

- Canonical progress ledger: docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json.
- Frozen original input/output/notes are retained verbatim as structured data for each of the 537 edges.
- Each connection is audited under its target node; code and test evidence are required before a verified status.
- No edge is automatically marked verified because a module exists, an owner is registered, or a diagnostic run returned. Existing tests remain scoped evidence.
- Generator/validator: tools/build_work_instruction_integration_ledger.py. It preserves recorded audit evidence when regenerating the readable files.

## Settings integration completed during the earlier scoped audit

- Existing planning_settings.resolve_settings now validates the workflow envelope before capture/queueing; prepare uses that exact immutable snapshot. Invalid settings no longer become queued jobs.
- /api/workflow/settings/schema exposes SettingsRequest.model_json_schema through the existing UI download area.
- 3 focused settings integration tests passed, including source-bound consumer fingerprints and project override provenance. The other 15 affected workflow regression tests passed.
- An initial new test fixture used an expansion limit below the existing candidate limit; the owner correctly rejected it. The fixture was corrected and all 3 focused tests passed. No owner constraint was relaxed.
- These checks do not establish every mindmap connection into/out of wi_settings; those remain explicit entries in the full graph ledger.

## Full-graph node 1 completed

Assembly data contracts (wi_contracts): all 33 incoming owned connections verified individually, comprising 31 exact shared-object import dependencies, the shared unit-vocabulary connection, and the instruction-workflow envelope/identity connection. Its 16 outgoing links remain pending at their target nodes. No backend contract change was required.

Verification: 280 selected contract/dependency/workflow checks passed; 3 explicit measurement-owner conversion checks passed; 7 graph completeness/regeneration checks passed. Exact edge IDs, code lines and test selectors are recorded in the canonical ledger. Current coverage: 1/86 nodes and 33/537 connections. Next: module_29, Measurements and unit conversion.

Node 2 (module_29) verified: 142 focused measurement-owner/WI-adapter checks passed. It has no incoming graph edges; seven outgoing connections remain checked at their consumers. Existing arithmetic, conversion, source attribution and invalid-unit behavior are preserved; no business logic was added. Current coverage: 2/86 nodes, 33/537 connections.

Node 3 (wi_settings) verified: all three incoming edges have code and test evidence; 84 focused tests passed. The UI settings schema and preflight connection were implemented using the existing resolver. Current explicit graph coverage: 3/86 nodes and 36/537 connections. Next: node 4, plan_contract. Protected file hashes remain unchanged.

## Node 4 completed; node 5 in progress

- Fixed XLSX header detection, honored source autofilter bounds, and retained surrounding notes and other sheets. Original workbook unchanged.
- Explicit Qty / assembly and Qty / parent columns now retain source-bound quantity bases. Plain Qty remains unresolved; contradictory overrides are rejected.
- Unspecified in STEP material stays unresolved through matching/reconciliation.
- Connected the editor's optional requirements array to native scene/reconciliation, validating current definition IDs and source contexts. Added the native request schema download.
- All 28 static dependency edges mapped: three current requirements imports and 25 validation-base relocations (direct or through VersionedRecord). No frozen node/connection was removed or changed.
- Verification: 151 affected workflow/matcher tests passed; 56 input/revision/ledger checks passed; an additional real scene -> native reconciliation test passed. An earlier run had 180 passes and seven audit/example failures; those failures were corrected and retested.
- Node 5: standalone authored worksheet generation still bypasses the single coordinator. The existing manual service supports unified generation; its UI connection is next.

## Node 5 completed; node 6 in progress

- Added work_instruction/authored_workflow.py as UI transport to the existing manual service and single instruction coordinator; native graph, converter, content checks and renderer remain the owners.
- Fixed authored UI output to retain the coordinator gate. Unassessed screen/print checks now show draft_pending_checks / preview only, with requested completion blocked. Publication failures expose no preview artifact. Native missing-tools/content diagnostics remain visible.
- Verified 27 affected UI/settings/revision tests; manual-service suite cases passed in the preceding combined run, and its four changed UI status expectations were corrected and retested. Chromium acceptance passed with the actual nine-component import: missing-content rejection, coordinator-backed preview, downloads, persistence, mobile layout and no runtime errors. Screenshots inspected; docs/integration_node5_visual_check.
- The original frozen LINK334 helper import is explicitly mapped to typed content findings and coordinator gating; the old _incomplete_pack helper was not restored.

## Nodes 6, 7 and 8 completed; node 9 in progress

- Node 6: 158 coordinator/diagnostic-command tests passed. All nine incoming connections preserve exact source/cache/settings versions, owner order, connection/joining updates, scoped diagnostic behavior and unresolved-input gates.
- Node 7: actual selected STEP capture and hash verified; nine physical occurrences retained. Source isolation/currentness tests and the actual captured run are the evidence. This input node has no incoming frozen edges.
- Node 8: actual supplied XLSX capture/preparation verified; nine rows and explicit per-assembly count retained. This input node has no incoming frozen edges. Unverified outgoing links are still owned by later target nodes.
- Actual run evidence: docs/CONVEYOR_BOM_INTEGRATION_ACCEPTANCE.json. BOM preparation passed. Nine CAD/BOM associations and population scopes remain unresolved; corresponding integration work stays pending at the matcher/scene nodes. No validated instruction was emitted.
- User then supplied aluminum and 1/4-inch fillet welds for all joining, with workplace/safety called standard. Saved original statement in Conveyor_A_Engineering_Declarations.json and prepared nine current-definition material requests in Conveyor_A_Engineering_Inputs.json. The user subsequently authorized best-judgment provisional assumptions; these will remain proposed rather than verified engineering evidence.

## Node 9 completed; node 10 in progress

- Added requirement_questions.py as transport from existing reconciliation results to InformationRequest. Stable IDs retain source/request revisions, numeric units, part/feature scope and original owner. Changed observations change the question revision; duplicate scopes are rejected.
- Both coordinators emit the questions; native status retains information exchanges and the existing UI displays open questions. Existing owner answer validation remains authoritative.
- Verification: 59 focused requirements/coordinator-feedback tests passed; the final 11 question/actual-conveyor-declaration tests passed, including current/stale answers and unchanged owner verdicts.
- Saved user-authorized provisional defaults in Conveyor_A_Engineering_Declarations.json: 6061-T6, GMAW/ER4043, AWS D1.2/D1.2M:2026 and a U.S. general-industry 1910.252 rule basis. Each is explicitly proposed and includes a primary reference. No qualified WPS, site controls, material certification or weld-zone strength was invented.
- The actual input-package test reconciles all nine aluminum declarations as supplied, while all nine assumed grade values remain provisional (no accepted scalar value) and produce open questions.

## Node 10 blocked: scoped welding-input handoff

- The native welding validator already exists. The missing connection is from the global all-joins fillet-weld declaration to current joint/query/occurrence-bound JoiningSpecification records; the existing proposal owner only emits mechanical-fastening and cylindrical-fit hypotheses. A complete welding input cannot be produced through that existing interface.
- Saved Conveyor_A_Welding_Proposal.json using the native ProcedureDeclaration contract and source hashes. The nominal 1/4-inch size converts through the existing measurement owner to 6.35 millimeter, with units-only validation. Weld locations, lengths, applicability, qualification and other unresolved procedure fields are not fabricated. Provisional defaults do not count as qualification evidence.
- Native tests confirm that missing WPS scope, applicability and qualification declarations remain blocking, and a proposed process does not pass as a verified procedure. The earlier broader joining run found an outdated calculation-example engine hash; the example was revalidated through the current calculation owner and rebound without changing its source payloads.
- Persisted actual source-bound material reconciliation: docs/CONVEYOR_DECLARATION_ACCEPTANCE.json and its referenced output directory. Nine aluminum declarations resolve as supplied, nine proposed grades remain provisional, and nine versioned questions remain open. This is reconciliation-only acceptance, not a new full CAD workflow run or engineering approval. The earlier full CAD/BOM run predates these declarations.
- Exact blocker and expected handoff: docs/CONVEYOR_JOINING_INTEGRATION_BLOCKER.json. Sequential audit stops at node 10 under workinstruction_integration.md's missing-backend-interface rule. Node 11 and later nodes are not promoted. Coverage remains 9/86 nodes and 92/537 exact connections; standalone UI is separate.
- No validated conveyor instruction or production release is claimed. The frozen mindmap, run_workflow.py and supplied BOM remain unchanged.

Final node 10 verification: 33 affected welding/qualification/calculation-example/ledger tests passed in 60.56 seconds (`tests/test_wi_conveyor_welding_input.py`, `tests/test_wi_assembly_joint_rules.py`, `tests/test_wi_integration_ledger.py`). Exact graph regeneration preserved all audit evidence; protected-file and BOM hashes match their baselines.

## Material clarification applied: 6061 and 1/8-inch thickness

- User statement: "Use aluminum 6061 1/8th inch thick across all material". Saved declaration revision 2026-11-28-3 and superseding source-bound inputs for all nine retained CAD definitions. Prior declarations, inputs, welding template and acceptance summary are preserved in docs/engineering_input_history/67b8b552f868ab5e5fc797ff936cc1bd22d2163e581a118b9cc484007c8cdc5e.
- Alloy 6061 is now declared rather than proposed. Nominal material thickness is declared as 0.125 inch; the existing measurement/reconciliation owners normalize it to 3.175 mm. The earlier T6 assumption is retained separately as proposed material_temper, not confirmed by the new alloy declaration.
- Updated the native welding template and refreshed all declaration references/hashes. Nominal member thickness is separate from the unresolved qualified WPS thickness range. The earlier 1/4-inch fillet-weld size remains unchanged.
- Actual reconciliation acceptance: all nine materials, nine 6061 alloy values and nine thickness values resolve as supplied. Nine provisional-temper questions remain; this replaces the former alloy questions. See docs/CONVEYOR_DECLARATION_ACCEPTANCE.json for the immutable captured run.
- Verification: 21 affected requirement-question, welding-input and exact-ledger checks passed in 5.65 seconds. No owner validation was weakened. Frozen files and original BOM remain unchanged.
- Coverage remains 9/86 nodes and 92/537 connections. The new declaration resolves nominal alloy/thickness inputs; node 10 still requires the scoped welding-input handoff and applicable procedure evidence. No full CAD workflow rerun or validated instruction release is claimed.

## Nodes 10–19 completed — scoped welding handoff and source-chain audit

- Node 10: added `work_instruction/welding_input_bridge.py`. The engineering JSON editor accepts `welding`; `/api/workflow/welding/schema` exposes its typed contract. Explicit joint/query/occurrence scopes bind a source-backed ProcedureDeclaration to native JoiningSpecification records. Changed input fingerprints produce revised records. Stale connection/source/evidence bindings, mismatched query endpoints, out-of-scope procedures and competing explicit specifications are rejected. The existing joining validator remains authoritative.
- Applicability, qualification, field statuses and source evidence are preserved. The adapter does not infer weld location/length or declare complete requirements, behavior or tooling. Conveyor A still needs reviewed scopes and applicable procedure evidence; the previous engineering acceptance remains reconciliation-only. See `docs/SCOPED_WELDING_INPUT.md` and the updated conveyor blocker record.
- Node 11: verified native manual-adapter RecipeHandoff, authored origin, incomplete-input rejection and existing service conversion.
- Node 12: verified CAD occurrence/BOM registry import into the existing worksheet, revision lineage and unassessed manual status. BOM quantities do not invent physical occurrences.
- Node 13: verified actual STEP interpretation and adapter geometry re-execution through the existing feature owner. Frozen LINK312's direct import is now delegated through workflow bindings/step_runtime; CAD-stage ownership remains in the existing coordinator. CADARCH_5 covers the supported normalized STEP path, with unsupported formats explicit.
- Nodes 14–17: verified exact preserved source bytes into intake, adapter dispatch, assembly identity/placements, and metadata/PMI extraction with unsupported/loss statuses retained.
- Nodes 18–19: verified real external-form and hole recognizer calls from the interpreter and feature-owner re-execution, with original topology/evidence and unresolved classifications preserved.
- Verification: 11 welding bridge tests passed (10 native checks plus the local HTTP schema test); 92 manual tests passed; 420 affected CAD/source/recognizer tests passed; all 3 new sequential handoff tests passed; 35 welding/ledger/manual-boundary regression checks passed; 9 workflow/coordinator regressions passed; 7 final exact-ledger checks passed. Counts overlap and are not a unique test total. The first HTTP attempt was blocked by the sandbox's loopback restriction and passed with local socket access. Two new test fixture expectations were corrected to use the existing snapshot factory and `manual_worksheet` origin before passing.
- Tracker now records **19/86 nodes and 108/537 connections verified**. All 16 newly audited incoming connections have code/test evidence; downstream outgoing edges remain owned by their target rows. Next: **node 20, module_56 (cad_surface_features.py)**. Stopped after the ten-node batch required by `workinstruction_integration.md`.
- Frozen mindmap files, `run_workflow.py`, supplied BOM and engineering declaration artifacts were not modified. No new full conveyor workflow run, validated instruction, or production release is claimed.

## Nodes 20–29 completed — CAD evidence handoffs and BOM intake

- Continued at the first unreviewed row, node 20, and audited ten nodes sequentially through node 29. The tracker now records **29/86 nodes and 140/537 exact connections verified**, adding 32 incoming connections. Next: **node 30, sem (bom_semantics.py)**. Outgoing edges remain owned by their target rows; UI counts remain separate.
- Nodes 20–23: verified actual surface-recognizer invocation from both interpretation and feature re-execution; source-hashed interpreter reports, definition mappings and physical occurrences into the catalogue; current catalogue/placement and verified bytes into features; persisted CAD JSON roundtrip and stale-source rejection.
- Node 24: fixed a runtime integration gap. The initial coverage report previously omitted later mating, fastener, physical-property and location results. `NativeRun.refresh_coverage` now passes the actual available packages to the existing coverage owner before coordinator publication and when the scene requests coverage. Its revision binds the supplied result references, and the updated report is persisted. Failed evidence validation removes the earlier in-memory report from consumer access and records `needs_information`. Missing owners remain `not_supplied`; no inference or replacement business logic was added.
- Nodes 25–28: verified real workflow dispatch into the existing mating, identification, physical-property and location owners, including matching source/metadata records, explicit mating policy, occurrence poses, source replay and dependency rejection. Missing tolerances remain an information request; missing mating blocks location dispatch. Candidate geometry does not establish joints, hardware identity, engagement or torque. Geometry without mass/density evidence retains unresolved mass.
- Node 29: verified standalone BOM intake and instruction workflow use the same parser and preserve source hashes, original bytes, units, explicit quantity bases and diagnostics. Duplicate headers reject at both entrypoints. Plain quantity does not acquire an assembly basis. The native workflow does not discover or call a configured model.
- Verification by node: 20 — 17 passed; 21 — 74; 22 — 51; 23 — 13; 24 — 2 new handoff checks plus 43 affected coverage/workflow/settings checks; 25 — 44; 26 — 65; 27 — 57; 28 — 40; 29 — 26. The final exact-ledger completeness/regeneration suite passed 7 checks. These are scoped test executions, not a full repository test run. Two settings HTTP checks initially encountered sandbox loopback denial (`WinError 10013`) and passed with local socket access. One new mating test initially asserted Python object identity; it was corrected to compare exact native records because the owner replays/reconstructs live packages. No owner validation was relaxed.
- Frozen mindmaps, `run_workflow.py`, supplied BOM and engineering declarations remain unchanged. This batch verifies integration handoffs; it does not establish a validated Conveyor A instruction or production release.

## Nodes 30–39 completed — BOM handoffs, intake publication and scene currentness

- Continued at the saved node 30 checkpoint and verified ten nodes sequentially through node 39. Coverage is now **39/86 nodes and 159/537 exact connections verified** (19 newly audited incoming connections). Next: **node 40, ops_context (operation_context.py)**. Standalone UI counts remain separate; outgoing edges stay owned by later target rows.
- Nodes 30–33: verified parser-to-semantics, deterministic description evidence, normalized quantities and conditional measurement fallback. Source hashes, row locators, original values, explicit quantity bases, unresolved units and conflicting dimensions survive the handoffs. Fallback ranges remain review candidates, not manufactured scalar facts.
- Nodes 34–35: verified optional description dispatch, schema/source-quote rejection, metering, cache reuse, changed-settings invalidation, budget exhaustion and provider failure. Model fixtures were used; no live provider calls were made. Native CAD workflow model discovery remains disabled.
- Node 36: connected standalone BOM intake to the existing RunStore using `work_instruction/bom_intake_reporting.py`. Each successful parse publishes an immutable diagnostic artifact/report and returns the native receipt; the existing convenience JSON remains available. Changed sources and input/output collisions reject. Publication errors propagate before new convenience output is written. Repeated calls create separate runs without changing historical publications. Engineering acceptance remains unassessed and release authorization false.
- Node 37: verified the frozen parsed-BOM boundary through the existing `plan.BomPreparation` and persisted `parse.json`, retaining original parser JSON, issues and source binding. No duplicate parsed-data contract was introduced.
- Node 38: verified real workflow dispatch to the existing matcher with exact BOM, structure, metadata and original bytes. Ambiguity, identity conflicts, unresolved population scopes and quantity discrepancies remain explicit.
- Node 39: fixed a runtime connection failure found by the new real STEP/BOM test. The matcher default context previously inherited an unrelated coverage revision; scene coverage refresh then made that inherited reference stale. Default matcher context now excludes that unrelated coverage dependency. The scene still requires the exact current coverage report, and explicit stale contexts reject. Scene preserves occurrences, hierarchy, frame composition, normalized-unit evidence, original observations and reconciliation results. Frozen static import relationships now represented through shared contracts/adapters are documented individually in the ledger.
- Verification by node: 30 — 12 passed; 31 — 14; 32 — 18; 33 — 13; 34 — 18; 35 — 2; 36 — 3 new intake + 2 entrypoint + 83 reporter checks; 37 — 3; 38 — 2 runtime + 45 matcher checks. Node 39: 41 existing scene/reconciliation checks passed; its new runtime test initially exposed the coverage issue and passed after the fix. All **16 new batch tests** passed together; **10 affected runtime/coverage regressions** also passed. A new unit assertion was corrected to the owner's canonical `stonair_piece` unit; no conversion behavior changed. These are scoped test executions, not a full repository test run.
- Frozen `Full_Process_Mindmap.html`, `run_workflow.py`, original BOM and engineering declarations/inputs retain their original hashes. This batch establishes integration handoffs, not a validated Conveyor A instruction or production release.
- Final exact-graph verification: 7 ledger completeness/regeneration tests passed; regeneration preserved 39 verified nodes and 159 verified connections.

## Node 40 resumed — runtime binding repaired; source handoff blocked (historical; resolved below)

- The saved checkpoint was the next unreviewed node 40, so the requested ten-node batch is 40–49. This batch stopped at node 40 under `workinstruction_integration.md`'s explicit missing-backend-interface stop condition; nodes 41–49 were not advanced.
- Connected `NativeRun.publish_workflow` to the existing `operation_context.bind_operation_context` through `NativeRun.operation_binding`. Each early/state context invocation now receives the existing owner's exact-call and current-catalogue validation instead of direct normalization and cached readiness. Supplied source facts, quantities, evidence and missing-information findings remain native. A rejected refresh removes the previous ready runtime product and request; a corrected current request can be retried.
- Verified three incoming connections: `CADARCH_16` (current canonical catalogue/action identity), `OPSSCOPE_units_ops` (shared measurement owner and original quantity attribution), and `WORKFLOW_operations` (invocation-bound dispatch, refresh rejection and explicit missing operations). Added six focused runtime/contract tests in `tests/test_wi_node40_runtime_integration.py`.
- **Blocker: `CADARCH_15`.** `reviewed_joining_bridge.Consumer` supports four downstream planning consumers, but no operation-context consumer or source-owned projection of its actual joining handoff into operation declarations. The normalizer's synthetic `OperationInput(kind="reviewed_joining")` tests demonstrate declaration validation, not an authenticated handoff from actual joining records. Supplying a consumer label alone would not establish joint/action scope, review provenance or unresolved-finding preservation. See `docs/NODE40_INTEGRATION_BLOCKER.json`. The manual graph and manual recipe input edges remain unreviewed; they were not promoted from synthetic input-kind tests.
- Verification: **107 affected tests passed in 82.18 seconds**, covering operation context, its regressions, the new runtime tests, native runtime/CAD/rendering and exact-ledger checks. **7 additional post-update ledger checks passed**. The first attempt used the system Python, which lacks `pint`; all final checks used the existing project `.venv/Scripts/python.exe`, with no dependency changes.
- Tracker regenerated with **39/86 nodes and 162/537 connections verified**. Node 40 remains `blocked_missing_backend_interface`; no ten-node completion is claimed. Resume with the reviewed-joining operation projection contract, then the two manual input edges, before advancing to node 41.
- Frozen `Full_Process_Mindmap.html` matches the ledger architecture hash. `run_workflow.py` matches its copy-manifest baseline. Neither protected file was edited. No validated Conveyor A instruction or release was produced.


## Nodes 40–49 completed — 2026-11-28

This completes the requested ten-node batch, 40 through 49 inclusive, and supersedes the historical node-40 blocker above. The canonical ledger and both generated trackers now contain **49/86 verified nodes and 233/537 verified connections**. All 74 incoming connections owned by nodes 40–49 are verified; outgoing edges remain scheduled at their consumer nodes. **Next: node 50, `wi_reviewed_joining`.** No nodes beyond 49 were promoted.

- **40 — Operation context:** invocation-bound native normalization now receives actual reviewed joining, authored graph/recipe and canonical action evidence. Exact source records, review findings, dependencies, steps and original action quantities/ranges are retained. Missing station, phase and engineering facts remain missing. The earlier blocker was resolved through the existing owner reload contract and a transport adapter, without adding engineering rules.
- **41 — Workplace context:** the native binding checks exact invocation, site/source scope and evidence currency. Rejected refreshes cannot leave a previous ready product active.
- **42 — Handling context:** exact operation/site/state scope and actual tooling handoffs are checked. A ranked candidate cannot become a reviewed handling selection.
- **43 — Safety sources:** native registry evidence and review status reach the coordinator unchanged.
- **44 — Safety applicability:** native planning/execution classifications, requirements and requirement assessments survive the runtime handoff; readiness is not physical approval.
- **45 — Connection queries:** CAD entry, proposals, validation, reviewed joining, geometry actions, subassembly planning, calculations and tooling use current native connection evidence. Explicit queries check assembly scope; retrieval does not recursively generate joining proposals.
- **46 — Joining proposals:** current connection/BOM evidence reaches the native owner. Proposals remain proposals; downstream base/prerequisite paths use existing consumer-scoped handoffs.
- **47 — Joining calculations:** native jobs, proposal evidence, settings and original measurements remain intact. Unsupported calculation methods and missing capabilities appear in runtime diagnostics.
- **48 — Joining tooling:** calculations reach tooling through the native handoff. Explicit proposal/hypothesis scopes can produce incomplete draft jobs, exposed through the joining-draft schema endpoint. Search alternatives bind the exact action/state. Full execution requests, bundles and original receipts return to tooling without committing state. Generic execution success remains unknown access; a native access verdict must be supplied explicitly and is not overwritten by generic feedback.
- **49 — Joining validator:** native calculation/tooling handoffs, explicit welding/specification inputs, proposal drafts, shared contracts and settings reach the existing validator. Selected subassembly ownership conflicts return with original scope and target evidence and block reuse of the previous validator product. Unselected alternatives remain distinct. Changed declarations supersede old feedback and require a new subassembly pass. Existing reviewed-joining/support/prerequisite/state paths retain native validation evidence; frozen historical import relationships are explained in the ledger rather than restored as duplicate calls.

### Validation

All **36 focused integration cases** across `tests/test_wi_node40_runtime_integration.py` and `tests/test_wi_nodes_41_49_integration.py` passed across the final batch and targeted correction runs. The batch run also passed all 7 native workflow-runtime checks. Final corrected node-40/ownership checks: **11 passed**; execution-to-tooling/ownership feedback run: **3 passed**. These counts overlap and must not be summed as unique tests.

Affected owner suites were run as each node advanced: workplace/authored transport (134 passed, local HTTP test separately); handling (121 passed); safety registry (125 passed); safety applicability (150 passed); connection/interface (57 passed); proposal/review (39 passed); calculation/review (74 passed). Tooling/search/state execution initially passed 68 tests with one stale example-engine failure; refreshed example engine metadata and the tooling contract rerun passed all 13 tests. Engineering inputs in that example were unchanged. A temporary handling-owner line-ending change was restored to the exact original bytes before the final runs.

For node 49, the joining validator, reviewed handoff, support, prerequisite, welding-input and subassembly suites passed **71 backend tests**. The remaining localhost schema test initially failed with sandbox `WinError 10013`; its authorized rerun passed (**1 passed**). The draft-schema/local-transport endpoint check also passed. Final exact-graph regeneration/completeness checks: **7 passed**.

New test fixtures were corrected to use native measurement fields and coherent revised declaration/context evidence; all failed cases were rerun successfully. Verification used the existing `.venv/Scripts/python.exe`. This is affected-path verification, not a full repository test run or a production work-instruction release.

`Full_Process_Mindmap.html` and `run_workflow.py` remain unchanged, with SHA-256 hashes `eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f` and `62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6` respectively. Native engineering owners remain authoritative; missing inputs, review requirements and unsupported capabilities remain explicit.


## Node 50 resumed — runtime handoff repaired; authored declaration interface blocked

The saved position is the first unreviewed node 50, so the requested ten-node batch is 50–59. Sequential advancement stopped at node 50 under `workinstruction_integration.md`'s missing-backend-interface rule; the ten-node batch is **not complete**.

- Fixed `NativeRun.request_for` to compare current connection evidence after resolving and validating the joining request. Previously an explicit JSON `validation_request` skipped the object-only check in `native_defaults`.
- Fixed refresh behavior to remove the previous joining handoff and request before attempting dispatch, including missing-validator and rejected-input paths. A corrected current request can be retried.
- Runtime reporting now exposes the handoff's original unresolved findings as `needs_information`. Incomplete declarations and adverse reviews retain their native status, review provenance, tooling alternatives and withheld hardware allocation.
- Audited nine incoming connections: `LINK105`, `LINK106`, `LINK313`, `LINK359`, `LINK410`, `CONNQUERY_wi_reviewed_joining_response`, `JOINSPEC_input_handoff`, `JOINSPEC_validation_handoff`, and `JOINTOOL_suggestions`. The ledger identifies code and test evidence separately, including historical import relationships now carried through bindings or validated source references.
- **Blocker — `LINK103`, authored recipe to joining declarations:** `RecipeHandoff`/`AssemblyJoint` preserve specification references, but do not export the full source-bound `JoiningSpecification` records required by the validator. The inspected authored workflow and native input schema provide no recipe-to-declaration resolver/submission interface with current CAD occurrence/query mapping. Explicit specification, welding and proposal-draft inputs do not prove this separate recipe edge. Casting a reference into a full declaration is rejected. No engineering facts were reconstructed from authored prose.
- Required next interface and reproducible contract check: `docs/NODE50_INTEGRATION_BLOCKER.json`. Resume node 50 by supplying the authored-source export/resolver and exact current mappings, then route them through the existing validator/handoff. Nodes 51–59 remain unreviewed.
- Tracker regenerated at **49/86 verified nodes and 242/537 verified connections**, up from 233 connections. Node 50 remains `blocked_missing_backend_interface`; UI counts remain separate.
- All eight focused tests in `tests/test_wi_node50_runtime_integration.py` passed together. Eleven affected CAD coordinator/enrichment tests passed. Seven post-update exact-graph checks passed. Baseline tests reproduced four runtime failures; one revised-query test initially hit the earlier context revision-conflict guard and was corrected to use a distinct current query identity, exercising the JSON-specific guard directly. No owner validation was relaxed.
- `Full_Process_Mindmap.html` and `run_workflow.py` retain the hashes recorded in the preceding batch. No new Conveyor A acceptance run or production instruction release is claimed.

Final affected-path result: the broad owner/runtime/ledger run completed with 68 passes and the one pre-correction fixture assertion described above (352.37 seconds). Its corrected test passed individually, then all eight final node-50 tests passed together (71.65 seconds). Together with the 11 CAD checks, this covers **81 distinct passing cases**: eight node-50 cases and 73 affected regressions. The additional seven post-update ledger checks repeat already counted cases. No unresolved test failures remain; the missing authored-declaration interface remains an explicit integration blocker, not a test pass or completed node.


## Nodes 50–59 completed — recipe resolution, base feedback and canonical action handoffs

This batch supersedes the preceding node-50 blocker. No backend file was missing: full joining declarations already live in `ValidationRequest.specifications` and the reviewed handoff's retained validation request. `recipe_joining_bridge.py` resolves authored catalogue references against that inventory, checks exact joint/occurrence/current-connection bindings, preserves separate review provenance, and binds the recipe/catalogue fingerprints into the handoff. Missing declarations or mappings remain explicit input errors; authored prose is not interpreted into engineering facts.

The ten nodes were handled in integration order, using existing domain owners:

- **50 — Reviewed joining:** connected the optional authored recipe input to the existing validator declaration inventory. Currentness/rejection, incomplete declarations, adverse reviews, changed recipe revisions, and the earlier refresh fixes are tested. The existing workflow-schemas endpoint now includes the authored recipe schema. The blocker JSON is marked resolved and preserves its historical finding.
- **51 — Base input handoff:** consumer-specific routing now reuses the verified joining result rather than rerunning validation. The scoped handoff reference is added to the consumer context. Proposal drafts retain their existing validator/handoff path and unresolved status; no rigidity is inferred.
- **52 — Structural candidates:** current base inputs feed the existing bounded candidate owner. The optional `base_retry` input binds a current selection reference and its exact reevaluation attempt. Original candidate budgets cannot grow; attempts cannot be consumed twice within a run. Candidate generation retains missing physical inputs and source-tree priority.
- **53 — Base support:** verified native inventory/settings transport and actual state-support dispatch to the shared static evaluator. Missing mass, contact, load-path and support evidence remain unresolved; no duplicate physics was added.
- **54 — Base selection:** original downstream unit/support/coverage/search records can be routed through `planning_feedback`, with exact source and target request references. Whole original reports are retained. Only an unchanged consumer-scoped native bundle may enter the existing readiness feedback contract; an action/state report cannot be relabeled as a candidate certificate. Missing scoped checks remain explicit and block coordinator readiness. The frozen base stage uses `wi_base`, while its selected result comes from `wi_selection`; the readiness gate handles that mapping. Base refreshes invalidate dependent action/state products.
- **55 — Independent units:** connected optional current receiving-base context without making it mandatory for source-tree analysis. Current scene, connection, joining ownership, poses, completion requirements and selected scopes remain native. Original execution/support/mount/state/search/handling evidence is retained without claiming physical completion; unrelated source contexts and stale target mappings reject.
- **56 — Dependency boundary:** `unit_action_graph.py` publishes existing compiler requirements as awaiting a canonical catalogue, then publishes their exact canonical action mappings and existing prerequisite rules. Original unit, compiler and catalogue identities remain linked; stale compilation rejects. This is a data boundary, not another scheduler.
- **57 — Geometry actions:** the selected base supplies its exact orientation through `base_geometry_bridge.py`; the geometry owner still owns all transforms and candidate generation. Current joining/connection evidence is retained. Inconsistent selected orientation, stale source evidence and unresolved directions remain explicit.
- **58 — Unit compiler:** reuses scope selections already supplied to the unit owner and compiles only those explicit scopes. Roles, poses, completion/mount requirements and missing semantics remain unchanged. Its output publishes the dependency boundary without inventing canonical IDs or selecting every unit automatically.
- **59 — Action catalogue:** the existing catalogue owner merges geometry/joining/unit fragments. Existing normalized constraints are attached without regenerating actions. Canonical alternatives bind the exact active action/state and original source/joining history. `diagnostic_mapping` calls the existing proposal-to-catalogue mapping owner and preserves all state, execution, sequence and whole-plan coverage gates.

### Runtime input and revision behavior

The native JSON editor retains its existing owner request/argument contract. Optional additions are:

- `recipe`: the existing authored `RecipeHandoff`, whose joining references must resolve exactly in the current validator request.
- `base_retry`: `{ "selection": <RecordReference>, "attempt": <current reevaluation attempt_sha256> }`.
- `planning_feedback`: target owner (`wi_selection` or `wi_independent`) to an array of `{ "source_owner": <supported owner>, "source": <exact source result reference>, "target": <exact original consumer request reference>, "native": <optional existing scoped feedback record> }`. Original search audits are retained with the search outcome. Unknown routes reject. Reports needing scoped checks cannot unlock the coordinator.
- `diagnostic_mapping`: the existing `CanonicalProposalMapping`; both current proposal and catalogue must be available, and native mapping validation remains authoritative.

Explicit missing-data states are still valid integration outcomes. None of these adapters invent engineering declarations, recast action receipts as base/unit certificates, authenticate supplied review metadata, or bypass native readiness gates. Refresh/rejection removes stale runtime products and downstream cached results; historical files remain evidence, not active results.

### Verification and checkpoint

Affected native suites were run as the nodes advanced: reviewed joining plus node-50 runtime (20 passed); base intake (12 owner tests passed, corrected runtime fixture passed separately); structural candidates (12 passed); base/static support and its two handoffs (30 passed); selection and initial feedback checks (9 passed); subassembly plus runtime handoff (14 passed); dependency/prerequisite checks (7 passed); geometry plus selected orientation (10 passed); compiler plus runtime graph publication (7 passed); catalogue and runtime alternatives/mapping (9 passed).

The combined batch subsequently passed **37 tests** across the then-current node-50, nodes-51–59 and workflow-runtime suites. Additional final runs passed **8 original downstream-source route cases**, **16 schema/handling/geometry/prerequisite/motion checks**, **2 corrected coordinator-feedback/invalidation checks**, **2 final catalogue-alternative/mapping checks**, and **8 ledger/draft-regression checks**. These counts overlap and must not be summed as unique tests. All checks used the existing `.venv/Scripts/python.exe`; no live model calls or dependency installation were needed.

Test fixture corrections included using the runtime's declared dataclass package boundary, comparing a support result's request reference rather than its request object, and using the frozen `wi_base` coordinator owner ID. The readiness test exposed and fixed the real stage-to-selection feedback lookup. Corrected cases passed; no native validation rule was weakened.

Tracker coverage is now **59/86 nodes and 318/537 exact connections verified**. Next checkpoint: **node 60, `wi_prereq_bridge` (Base-to-prerequisite handoff)**. All ten nodes 50–59 are complete; outgoing connections remain owned by their later target rows and UI counts remain separate. The final ledger records per-node implementation/test evidence and the special limitations of feedback/diagnostic mappings.

`Full_Process_Mindmap.html` and `run_workflow.py` retain SHA-256 hashes `eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f` and `62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6`. No supplied engineering declaration or BOM was changed. This is integration verification, not a new full Conveyor A acceptance run or production release.

Final supplementary contract checks: **2 passed** for candidate retry budget/unknown-attempt rejection and unchanged scoped native feedback forwarding. These extend the final evidence recorded above.


## 2026-11-28 — nodes 60–69 runtime integration and explicit open connections

The prior checkpoint was **node 60, not completed node 60**. This batch inspected nodes 60–69 in order. It does **not** claim ten fully verified graph nodes. Node 60 is complete; nodes 61–69 have scoped runtime integration evidence and remain partially verified. The full-graph cursor stays at **node 61 (`wi_precedence`)**. The ledger now records **60/86 nodes and 358/537 connections verified** (40 newly evidenced connections), with all frozen IDs and UI counts preserved.

Implemented in `work_instruction/workflow_runtime.py`:

- Node 60: use current native selection/catalogue products, reject stale substitutions, and invalidate dependent prerequisites/state/validation after refresh or rejection. Preserve unresolved base mappings and original nested support/joining evidence.
- Node 61: forward native base/compiler rules to the existing normalizer, retain the constrained-plan publication, reject current source overrides, and invalidate stale downstream state.
- Node 62: seed the native journal from current catalogue/constraints; optional `state_checkpoint` loads an existing journal through `assembly_state.JournalStore.load`. Its path must resolve inside the captured run directory. The owner rejects corrupt/stale journals; this adapter does not accept transitions itself.
- Nodes 63–64: exercise native start hypotheses and geometry engine transport, including missing-axis/geometry outcomes. Starts remain hypotheses, never collision approval.
- Node 65: standalone installation uses the same configured native engine adapter as search. Missing engine capability remains unresolved.
- Node 66: exercise native exact-state support with endpoint/continuous-scope distinctions. Refresh invalidates dependent mounting/execution evidence.
- Node 67: standalone mounting can use the existing motion and support callbacks; missing capabilities and stale unit state remain explicit.
- Node 68: share specialist dispatcher construction between standalone execution and search; retain original specialist payloads and execution requests/results. Deferred execution does not erase search evidence. Missing upstream products cannot leave previous owner results active.
- Node 69: standalone native verification can consume original payloads/paths/motions retained from the current execution. Explicit verification requests take precedence over cached search summaries. An empty verification collection is incomplete. Support method identity uses the native owner stamp, including its solver dependency.

`tests/test_wi_nodes_60_69_integration.py` uses existing native-owner fixtures for forward and rejection checks. These synthetic cases validate wiring and evidence identity, not factory execution or a new Conveyor A acceptance run.

### Missing connections traced to consumer interfaces

The ledger distinguishes tested handoffs, unreviewed paths, and `blocked_missing_interface` edges. Full ten-node completion is blocked by these concrete missing source-to-consumer adapters:

- Node 61: `OPSSCOPE_prerequisites`, `PREREQSCOPE_joinrules`, and `SEARCHSCOPE_access_rules`. The prerequisite owner accepts base/compiler outputs and explicit `ConstraintRule` records; no source-validated adapter converts safety requirements, joining process/time declarations, or search obstruction feedback into canonical action/predicate rules.
- Settings edges into nodes 63–66 and 68: resolving a settings snapshot does not prove that native policy fields consume its numerical/solver/search limits. Explicit request policies remain available, but the effective-subset-to-policy connection is not verified.
- Node 66: `OPSSCOPE_support_context`. Handling check requests are not native state-specific contact/load/phase requests. The missing mapping must retain exact poses, devices, source evidence and unresolved facts.
- Node 68: `OSHA_6`, `OPSSCOPE_access_context`, and `OPSSCOPE_site_validation`. Safety obligations and handling/workplace context lack complete adapters to canonical check applicability and exact environment manifests with exclusions and validity scope.
- Node 69: `OPSSCOPE_verification`. Safety `ControlEvidence` is not an original `ValidationReceipt`/`OriginalPayload`. The current verifier has no adapter for exact rule/action/state/station control evidence. Wrapping references or rewriting them as passed receipts would lose the required semantics.

These gaps were not hidden by inventing engineering facts, relaxing native validation, or promoting generic bindings. Other unreviewed incoming edges remain unreviewed. Resume at node 61 and close its incoming edges before advancing the full-graph cursor.

Protected files remain unchanged: `Full_Process_Mindmap.html` SHA-256 `eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f`; `run_workflow.py` SHA-256 `62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6`.

Final provenance hardening: specialist execution/environment contexts are checked against the captured upload, including assembly/request revision, source hashes and settings bindings. An explicit evidence-verification request also removes an older cached verification summary before reevaluation.

### Final verification results

- Final focused nodes 60–69 integration suite: **16 passed** (120.81 seconds), including upload-context rejection and cache/dependency invalidation.
- Affected native/runtime regression suites: **121 passed** (457.46 seconds): prerequisite normalization, prerequisite regressions, state/journal behavior, starts, installation/motion regressions, native validation programs, execution checks, workflow runtime, nodes 51–59 integration and standalone motion studies.
- Ledger completeness/regeneration checks: **7 passed**, in the preceding 23-test combined integration/ledger run.
- Node 60 prerequisite owner suite plus its new runtime case: **5 passed** in the initial targeted run. Supplementary checkpoint/execution and verification-cache checks also passed. These supplementary counts overlap the final suite and must not be summed as distinct tests.

The first focused run found two failures: the new checkpoint input was not yet allowed by the top-level runtime schema, and a fixture assertion incorrectly assumed a mounting journal had no prior events. Both were corrected; the final focused suite passed. No native acceptance rule was weakened.

Graph regeneration validates exactly **86 nodes / 537 connections**, retaining **60 verified nodes / 358 verified connections**. Full ten-node graph completion is explicitly unfinished for the missing consumer adapters listed above.

## 2026-11-28 — completion of the requested nodes 60–69 batch

This entry supersedes the partial checkpoint above. All **111 exact incoming connections** belonging to nodes 60–69 are now audited, including the 71 previously open connections. The ledger records **69/86 nodes and 429/537 connections verified**; the next cursor is **70 (`wi_sequence`)**. Frozen IDs, edge metadata and the separate UI counts are unchanged. Historical dependency edges were checked against their current contract/coordinator routes; this does not assert that every old direct import still exists.

The remaining work was incomplete because source-specific consumer adapters and settings bindings were missing, not because every underlying backend program was absent. The top-of-file node-10 summary was also stale. Both the wiring and progress summary have been corrected.

- Node 61: `prerequisite_source_bridge.py` binds original safety requirements, joining specifications and search attempts to explicit canonical rule mappings. It rejects stale subjects/catalogues, lost evidence and changed safety phases. Unmapped requirements remain unresolved. Elapsed rules require an original duration observation and the existing unit-conversion owner.
- Node 62: compiler requirements and original unit membership reach the current constrained plan and state journal. Definitions do not create completed milestones. Existing state-owner tests cover acceptance, rejection, replay, recovery invalidation and atomic checkpoint behavior.
- Nodes 63–68: `validation_settings_bridge.py` binds effective settings to native attempt/case/pair/dispatch limits and numerical roundoff. Unsupported explicit settings reject rather than being silently ignored. Standalone and search validation share the native specialist dispatchers and original-evidence capture.
- Nodes 64–68: `validation_source_bridge.py` retains exact safety, workplace, handling, independent-unit, joining and tooling originals. It checks source/action/state/plan identities, equipment geometry references, support evidence links, canonical tooling packages and reviewed combinations. Missing geometry placement remains unavailable; supplied placements are retained without inference.
- Nodes 66–69: safety and handling boundaries now preserve the full native `PlanningState`, including constraints and milestones, through JSON serialization. Previously their base-state fields rejected that richer state or could lose its identity.
- Node 69: verification retains context originals separately from specialist receipts. Missing controls, mismatched scope and stale joining/tooling sources cannot become passed physical evidence. Current-source omission is rejected by the runtime.
- The CAD coordinator now routes its standalone `validation` stage, retains the original bundle, and requires matching verified evidence before readiness. Prerequisite readiness respects native unresolved findings.

### Input handoff

The existing engineering-input JSON editor accepts top-level `prerequisite_handoffs`: an array of `RuleMapping` objects containing `source`, `catalogue`, `subject`, and original `rules`. An empty rule list needs an explicit `no_ordering_basis`; applicable safety requirements cannot be discarded that way. `duration_source` must identify an original observation when elapsed time is supplied. The schema endpoint exposes the mapping schema and full planning-state schema. Validation requests retain `source_context`; runtime-produced current sources are attached automatically and stale supplied copies reject.

### Verification

**568 distinct affected test cases passed after corrections**, comprising:

- **382** native/state/search/context/settings/runtime cases: 380 passed in the main run; two localhost HTTP cases initially hit Windows sandbox socket denial (`WinError 10013`) and then passed in the approved outside-sandbox rerun.
- **49** focused cases: 20 source-integration tests, 16 nodes-60–69 runtime tests and 13 coordinator-binding tests. The final source suite passed after the tooling-package correction. A fixture was updated to provide the required upload context, and the unit-state test was corrected to require no completed milestones in the initial state.
- **130** related compiler, nodes-51–59, instruction-content/rendering, diagnostic-proposal and standalone-motion regressions.
- **7** frozen-ledger completeness/regeneration guards.

These are synthetic integration and rejection tests, not a new factory acceptance run. Native limitations remain explicit, including unsupported rotation/tool-envelope phase composition and moving support qualification. Missing engineering inputs, exact control evidence and device placements still prevent an unsupported validation pass. No production release is claimed.

Protected files remain unchanged: `Full_Process_Mindmap.html` SHA-256 `eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f`; `run_workflow.py` SHA-256 `62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6`.

## 2026-11-28 — completion of nodes 70–86 and the frozen integration graph

The user requested all remaining nodes through 86, superseding the usual ten-node batch stop. Nodes 70–86 were checked in sequence against their exact incoming contracts and existing owners. All **108 remaining connections** are recorded with code, test and scope evidence. The final ledger contains **86/86 verified nodes and 537/537 verified connections**, with unchanged frozen identities and separate UI counts.

The remaining gaps were in consumer wiring, original-source preservation, checkpoint restoration and publication invalidation. Existing backend programs alone did not close those connections.

- Nodes 70–72: both search consumers receive resolved native limits. Search checkpoints are confined to the current run; resumed original evidence is reverified and matched to accepted checkpoint requests and original receipts. The planning-boundary report retains the original unit graph and diagnostic mappings, and reports coverage only from the current native coverage result.
- Nodes 73–75: coverage retains coordinator requirements and original safety obligations. The new instruction source bridge carries exact safety controls, joining declarations and authored wording into native content and recipe conversion. Safety control evidence remains distinct from physical validation receipts. Stale coverage, content and source overrides reject.
- Nodes 76–77: manual illustrations now use the shared native manifest and asset contracts. Required assets need explicit source geometry/state and supplied assets; optional omissions remain explicit. Rendering requires current conversion and illustrations. Failed refresh retracts mutable instruction aliases.
- Nodes 78–80: manual graph, conversion and service paths preserve authored provenance, exact source context, edit conflicts, rollback and immutable publication receipts. Manual drafts remain physically unassessed.
- Nodes 81–83: original safety review tasks remain blocking findings, revision changes invalidate old review decisions, and current publication cannot expose stale instruction aliases. The optional model-metering event sink records actual call/cache/budget outcomes in RunStore, preserving unknown metrics versus zero; tests use an offline fixture and make no live model calls.
- Nodes 84–86: only explicitly selected native independent-unit candidates become provenance-bound diagnostic hypotheses. CLI publication/error paths and shared standalone motion dispatch retain native scope, reports and unsupported capabilities.
- A coordinator comparison previously rejected valid evidence because execution and verification have different native bundle envelopes. It now compares exact requests and original receipts; a positive regression covers the valid distinct-envelope case.

### Explicit input and reporting interfaces

The runtime accepts top-level `search_checkpoint` and optional `search.evidence_checkpoint` (default `wi_native.json`), confined to the run directory. Native manual service factories and authored generation accept explicit `source_context`. Metering accepts an optional `event_sink`; `run_record_sink` binds actual metering rows to an explicit RunStore manifest. No source facts, geometry or approval are synthesized.

### Final verification

**520 distinct affected test cases passed after corrections**:

- **147** search, validation, instruction, rendering, coordinator, runtime and prior source-integration cases.
- **271** manual graph/service, RunStore, proposal and motion cases.
- **62** proposal CLI and frozen-ledger cases.
- **21** new nodes-70–86 integration cases.
- **2** additional authored UI publication cases.
- **16** earlier intake/metering integration cases.
- **1** local HTTP transport/assets case, passed with approved localhost access.

Overlapping reruns are excluded from that total. The final current-code runtime/coordinator rerun passed **20 tests**. Final ledger regeneration confirmed exactly **86/86 nodes and 537/537 connections verified**, and all **7 ledger checks passed** again. Python compilation passed. These are affected synthetic integration and rejection tests; they do not replace the assembly-specific factory acceptance run. Existing unsupported physics and missing engineering inputs still block unsupported validation and production release.

Protected files remain unchanged: `Full_Process_Mindmap.html` SHA-256 `eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f`; `run_workflow.py` SHA-256 `62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6`.
