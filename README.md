# Stonair work instructions

Source snapshot of the standalone local work-instruction UI and Python backend, including the frozen **86-node / 537-connection** architecture, CAD processing, planning modules, schemas, examples, tests and integration evidence.

## Current status

This is the complete available source snapshot, **not a claim that the full native production pipeline is complete**. The graph integration audit and passing scoped tests do not establish end-to-end acceptance for an assembly.

The conveyor has a separate engineering-review draft path with CAD contact-based weld suggestions and an editable weld list. Native action-planning handoffs, feasibility/search/coverage and the production recipe/illustration/render path still have unresolved integration or engineering prerequisites. See [BUILD_STATUS.md](BUILD_STATUS.md) and [the current acceptance report](docs/CONVEYOR_CAD_WELD_DRAFT_ACCEPTANCE.json). The draft path must not be mistaken for successful native production validation.

## Start on Windows

1. Install a Python version supported by the pinned CAD dependencies in [requirements-cad.txt](requirements-cad.txt). The source environment used Python 3.14 and CadQuery 2.8.0.
2. Clone or download this repository into a writable folder.
3. Double-click **Setup Work Instructions.cmd** to create `.venv` and install dependencies.
4. Double-click **Start Work Instructions.cmd**. Keep its console open.
5. Open <http://127.0.0.1:8765/> if the browser does not open automatically.

Equivalent PowerShell commands from this folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-cad.txt
.\.venv\Scripts\python.exe -B -m work_instruction.standalone
```

The UI imports STEP/STP CAD, retains run reports and presents workflow progress, input questions and generated instruction artifacts. Saved data is local under `outputs/standalone/`, which is deliberately not uploaded. Use a different `--data-dir` for an independent workspace; do not open the same saved-run directory in two backend instances.

To stop, use the UI's **Stop** control and wait for the current native operation to reach its checkpoint. Once the run is stopped, press **Ctrl+C** in the launcher console. To restart the server, run the launch command again. Restarting the server is different from resuming a workflow; inspect its saved status before starting another run.

## Source layout

- [Full_Process_Mindmap.html](Full_Process_Mindmap.html): exact frozen architecture; download/open locally to view.
- [workinstruction_integration.md](workinstruction_integration.md): integration instructions.
- [INTEGRATION_SEQUENCE.md](INTEGRATION_SEQUENCE.md): 86-node integration order and evidence.
- [INTEGRATION_CONNECTIONS.md](INTEGRATION_CONNECTIONS.md): 537 exact connections.
- [docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json](docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json): machine-readable graph tracker.
- `work_instruction/`: native contracts, adapters, runtime, standalone HTTP server and UI assets.
- Root `cad_*.py` and engineering modules: CAD, BOM, joining, physical, manufacturing and context owners.
- `backend/`, `capabilities/`: shared application/domain code and capabilities.
- `schemas/`, `examples/`, `tests/`, `tools/`: contracts, fixtures, regression tests and maintenance tools.

`README.txt` and `COPY_MANIFEST.json` are historical rebuild records; they are not descriptions of the current package contents. Historical reports can contain paths to the original workstation and references to excluded run outputs. Tools that resume a particular saved conveyor revision require that local saved-run data and are not fresh-install demo commands.

## Verify

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest tests/test_wi_integration_ledger.py -q
.\.venv\Scripts\python.exe -m pytest tests/test_wi_cad_weld_draft.py tests/test_wi_review_draft.py -q
```

Additional native CAD tests can be substantially slower. Browser acceptance scripts require Chrome and their documented environment variables. Some historical acceptance scripts operate on saved local conveyor runs, which are not bundled here.

No LLM API credential is needed to launch the standalone UI. Optional upstream model features have their own configuration; the included Ollama configuration points to localhost. No model weights, Python environment, credentials, caches or saved production runs are included.

[SOURCE_SNAPSHOT_MANIFEST.json](SOURCE_SNAPSHOT_MANIFEST.json) records the copied source files and hashes. The repository README is added packaging documentation and is outside that source manifest.






SCope:

Repository: [heman-collab/workinstructions](https://github.com/heman-collab/workinstructions)

Complete guide and dictionary of program definition is a pdf file name: Dictionary Work_Instruction_Mindmap_Bubble_and_Connection_Guide. Use this when you need a definition of program and it's connection in simple words. Do not use this at first.
I would suggest to run a standalone app with an example. Name of step CAD file: assyconveyora_asm.stp and BOM: Conveyor_A_Mechanical_BOM. Upload CAD then it will ask you to upload BOM. Now check how system is working. Some weird popus starts because the complete integration is still pending. So you would have to integrate the system first. Check for missing connections, integrate them then rerun the system. Below are some tasks related to this issue.  

**Objective:** Complete the existing native backend pipeline from CAD input to readable, illustrated work instructions. Preserve the existing standalone UI and its API compatibility. Do not build another application or another separate draft generator.

1. **Audit and reproduce the unfinished backend pipeline**

   Read the mindmap, integration instructions, 86-node/537-connection tracker and current acceptance reports. Reproduce the conveyor’s blocked native execution and trace each missing handoff to its producer and consumer.

   **Deliverable:** A gap register containing the responsible modules, missing data, required fixes and tests. Separate integration defects from unavailable engineering facts. Record baseline execution times.

2. **Complete automatic preparation of CAD and BOM inputs**

   Connect geometry, assembly structure, occurrences, units, transformations, features, quantities and BOM associations into the native planning model. Generate internal references, queries, scopes and computational settings automatically.

   When no BOM exists, derive a labelled CAD inventory without inventing material or purchased-part specifications. Remove conveyor-specific assumptions from normal execution.

   **Acceptance:** New supported CAD files reach planning without users supplying internal IDs, frames, JSON structures or backend records.

3. **Connect CAD-derived joining suggestions to native joining modules**

   Feed contact analysis and weld suggestions into native joining specifications, joining rules and the joining handoff. Preserve the exact parts, contact faces and source revision behind each suggestion.

   Accept edits and rejections through backend inputs using the existing editor/API where available. Carry the supplied ¼-inch nominal fillet size without inventing weld length, side, size basis or procedure.

   **Acceptance:** Changing or rejecting a joint changes native joining and downstream planning results. Contact-based suggestions remain proposals until appropriately confirmed.

4. **Finish native action generation**

   Complete `wi_action_plan` and its connections to geometry, joining, subassemblies and base selection. Generate supported operations with explicit parts, dependencies, preconditions, state effects, completion conditions and required checks.

   These are backend-generated records, not questions for the user to answer.

   **Acceptance:** Every relevant part and joint is accounted for. The native precedence and state modules accept the generated catalogue. Unsupported operations produce explicit reasons.

5. **Implement consistent handling of unavailable engineering information**

   Distinguish known, proposed, missing, deferred, conflicting and failed information throughout the backend. Connect calculations, tooling, handling, support, workplace and safety modules to their real inputs.

   Preserve requested blank tooling/support/safety fields in the document, while retaining unresolved status internally. Support review output within the native pipeline without weakening production-validation gates.

   **Acceptance:** Missing engineering facts never become fabricated values or successful checks. Backend errors are not presented as questions asking users to construct internal records.

6. **Complete native sequence planning and feasibility execution**

   Connect precedence, state transitions, starting positions, motion, attachment, support, execution checks, search and coverage validation. Feed `wi_auto` proposals into this process rather than treating a proposal as a validated sequence.

   Use bounded search and report why a sequence is feasible, unresolved or impossible.

   **Acceptance:** Each selected operation has traceable dependencies and actual check results. Impossible cases cannot silently produce apparently validated instructions.

7. **Complete the native instruction-generation chain**

   Finish:

   `wi_output → wi_adapter → wi_illustrations → wi_generate`

   Generate readable part-specific instructions, joint labels, relevant settings and CAD illustrations. Integrate useful functionality from the separate draft generator into this chain, then remove the bypass from normal execution.

   Qwen may improve English wording, but engineering facts must come from native outputs. Provide deterministic wording when the model is unavailable.

   **Acceptance:** The native renderer produces the document, and every step traces to native actions and evidence. Text, illustrations and validation status agree.

8. **Complete backend continuation, editing and recovery**

   Preserve compatibility with the existing standalone API. Submitted answers must be saved and applied to the waiting stage. Joint or input changes must invalidate only affected downstream results.

   Implement reliable checkpoints, stop/pause/resume status, restart recovery and revision history. Preserve the existing local API protections.

   **Acceptance:** Automated API tests demonstrate answer submission, stale-edit rejection, interrupted execution, restart recovery and selective recomputation. **No frontend redesign is required.** Any unavoidable interface change must be documented with request/response examples.

9. **Optimize the connected backend**

   Profile geometry loading, contact analysis, nested report parsing, repeated validation, serialization and sequence search. Implement safe caching, spatial filtering, geometry reuse and bounded parallelism where supported.

   Bind caches to source content, settings and implementation versions so changed inputs cannot reuse stale results.

   **Acceptance:** Provide per-stage timings and memory measurements. Meet the agreed performance target without skipping required checks or counting failed/incomplete outputs as successful runs.

10. **Demonstrate completion and deliver the backend**

    Run the conveyor and previously unseen supported assemblies through the same native pipeline. Include missing-information, invalid-geometry and infeasible-sequence cases.

    Deliver the source commit, setup instructions, test fixtures, reproducible CLI/API commands, generated documents, timing results and an updated tracker. Demonstrate the result through your existing standalone UI as a final compatibility check.

    **Acceptance:** No manual backend patching or separate draft fallback is needed. Every required stage has execution or valid-reuse evidence; inapplicable branches have justified reasons. Generated review documents retain unresolved facts, and production validation remains properly gated.

**Performance requirement:**  Require at least **95% of the CAD to instruction to finish within 3 minute **, We will measure from available 100 part CAD input to generated document, excluding time waiting for user answers. 
