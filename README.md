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
