"""Build a self-contained, source-checked guide without importing the simulator."""
from pathlib import Path
import hashlib
import html
import json
import re

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'universal_operation_agent.py'
EXPECTED_SHA256 = 'c706db44502017d4346fc3d15f3386fb47f5452784bfba5b3319dab35c5235e9'

# Each nonblank source line has an individually authored explanation.
NOTES = '''
1|Module description: simulate a single operation through Step 4 and publish a structured result.
3|Defines the boundary: this file does not plan routes, schedule, aggregate operations or write into the planner.
4|Documents offline CLI mode as the default and points to the detailed contract guide.
5|Closes the module documentation string; it is descriptive text, not simulation logic.
6|Postpones evaluation of type annotations; it does not start any calculation.
8|Imports Python's command-line argument parser.
9|Imports deep copying so nested input data can be adapted without changing the caller's original document.
10|Imports hashing to fingerprint the input document.
11|Imports JSON reading and writing.
12|Imports filesystem path handling.
14|Imports Step 4 orchestration, quantity conversion, measurement validation and target checking. The mathematics stays in this dependency.
15|Imports the Parameter contract describing an expected unit and numerical limits.
16|Imports the helper that identifies an exact machine/configuration.
18|Names the output contract version, enabling consumers to recognize this format.
19|Starts the standard result categories: outgoing product, required feed, additions, scrap and reusable remnants.
20|Continues the categories: losses, rejects, material retention and acceptance yield remain separate.
21|Finishes the categories with processing time, energy and consumables.
22|Defines which Step 4 statuses can supply results. Conditional and provisional estimates are accepted but keep their labels.
25|Defines a small reusable text-field validator.
26|Checks that a value is a string containing something other than whitespace.
27|Stops with a field-specific error if the text is missing or empty.
28|Returns the original string. The whitespace check does not trim the returned value.
31|Defines the input adapter, which returns an operation and its result contract.
32|Documents its purpose: organize inputs without guessing quantities or yield.
33|Copies operation_context out of the request; a missing field becomes None.
34|Checks that operation_context is a dictionary/object.
35|Rejects a missing or incorrectly shaped operation context.
36|Loops over four required identity/name fields.
37|Checks that each required identity/name field is nonempty text.
38|Copies the operation's numerical observations, or starts with an empty mapping.
39|Checks the parameters container is a dictionary.
40|Rejects a parameters container that cannot map names to observations.
41|Visits each supplied operation parameter name.
42|Checks for prefixes reserved for material states, targets and tools.
43|Rejects collisions so caller parameters cannot overwrite the adapter's namespaces.
44|Copies incoming material states, defaulting to an empty list; no feed quantity is invented.
45|Checks that incoming states are supplied as a list.
46|Rejects an incorrectly shaped incoming-state container.
47|Copies the desired output object, defaulting to an empty object.
48|Checks that the target is an object.
49|Rejects an incorrectly shaped target_output.
50|Copies the optional top-level machine configuration.
51|Enters machine validation only when a top-level configuration was supplied.
52|Checks that this configuration is an object.
53|Rejects a configuration that is neither an object nor null.
54|Requires a nonempty manufacturer in the top-level machine configuration.
55|Requires a nonempty model in that configuration.
56|Checks for disagreement with an already selected machine in operation_context.
57|Rejects conflicting machine definitions instead of choosing silently.
58|Places the supplied machine into the operation passed to Step 4.
59|Handles the case without a top-level machine configuration.
60|Uses the operation's existing selected_machine instead. This branch does not repeat the manufacturer/model checks above.
61|Copies optional tooling/configuration context.
62|Creates a set for detecting duplicate incoming-state identifiers.
64|Defines a nested helper to add namespaced measurements and their source locations.
65|Checks that a state's or tool's parameters form an object.
66|Rejects an invalid parameter container and identifies its source path.
67|Loops over each measurement name and observation.
68|Requires a nonempty measurement name.
69|Checks that each observation is structured data, rather than a bare number.
70|Rejects an unstructured measurement. Unit/value validation happens later in Step 4.
71|Copies the observation before attaching metadata.
72|Adds a pointer back to the original input field unless one already exists.
73|Applies extra checks when these are tool measurements.
74|Checks whether a machine was identified for the tool.
75|Rejects tool numbers without a machine/configuration identity.
76|Checks an observation's existing machine identity against the selected configuration.
77|Rejects a tool observation belonging to another configuration.
78|Pins this tool measurement to the selected machine's identity.
79|Adds tool_id and configuration metadata to the observation.
80|Stores the observation under its prefixed name, such as incoming.stock.mass.
82|Loops through incoming states while retaining each state's list index for provenance.
83|Requires the state's identifier. Each list entry is expected to be an object.
84|Checks for duplicate IDs or dots that would interfere with parameter namespaces.
85|Rejects ambiguous state identifiers.
86|Remembers this ID for subsequent duplicate checks.
87|Adds this state's observations under incoming.<state_id>.<parameter>, with source pointers.
88|Adds requested-output observations under target.<parameter>. These are requirements, not accomplished results.
89|Handles tooling only if supplied.
90|Checks the tooling object type.
91|Rejects incorrectly shaped tooling.
92|Requires a nonempty tool_id.
93|Adds tool.<parameter> observations with machine/configuration checks enabled.
94|Replaces the operation's parameter mapping with the combined namespaced observations.
95|Preserves existing product-state context and adds incoming states and target output.
96|Completes that product-state object by adding the tool configuration.
97|Adds an empty assumptions list only if the operation has no assumptions key.
98|Copies the requested output mappings, called result_contract.
99|Checks that the contract is a list with no more than 64 entries.
100|Rejects an invalid or oversized result contract.
101|Creates a set to track unique result identifiers.
102|Loops through each output-contract entry.
103|Requires a nonempty result ID; entries are expected to be objects.
104|Checks whether the result ID was already used.
105|Rejects duplicate result IDs.
106|Records the ID as used.
107|Requires a category name. Custom category names are allowed; this is not an enum check.
108|Requires a human-readable statement of the result's meaning.
109|Defaults an entry's applicability to required; this does not provide a numerical default.
110|Checks applicability against the three allowed labels.
111|Rejects an unsupported applicability label.
112|Handles results explicitly declared irrelevant to this operation.
113|Requires a reason for not_applicable.
114|Checks that an inapplicable result is not also bound to a calculation.
115|Rejects contradictory applicability/binding instructions.
116|Handles results declared required.
117|Requires an output unit string; physical unit compatibility is checked later.
118|Requires the quantity basis, such as per operation or per batch. Here it is preserved as text, not mathematically verified.
119|Requires a reference to a calculated output.
120|Checks the basic @request_id.output reference syntax.
121|Rejects direct target copies or other unsupported binding formats.
122|For acceptance yield, requires an explicit mass or count basis.
123|Rejects an unspecified acceptance basis, preventing silent mass/count substitution.
124|Returns the adapted operation and checked result mappings.
127|Defines the public single-operation simulator class.
128|Defines construction with a working folder and an optional injected Step 4 engine.
129|Stores the output/work directory as a Path.
130|Uses the injected engine, or builds a default Step 4 engine with machine reselection disabled.
131|Disables new model generation by default and sets a provisional-model cache location. Existing eligible cached models can still be reused.
132|Creates Step 4's quantity helper for unit conversions; conversion formulas are not duplicated here.
134|Defines the main API: simulate one request document.
135|Copies the complete input to preserve an unchanged snapshot.
136|Validates and adapts the request. Invalid input can raise an exception before simulation begins.
137|Explains that physical-model selection, numerical assumptions and fallback belong to Step 4.
138|Calls Step 4 once, passing a list containing exactly this operation.
139|Retrieves the one operation's calculation result from the returned envelope.
140|Reads its separate calculation scenarios, or an empty list.
141|Detects that no scenarios were produced.
142|Creates an unresolved placeholder so the response still exposes missing results.
143|Converts each scenario independently into the operation-result contract.
144|Collects scenario completion labels.
145|Chooses overall status in order: partial, provisional, conditional, then calculated_for_declared_contract.
146|Starts the returned object with its schema version, overall status and operation identity.
147|Adds part, route and operation name for downstream traceability.
148|Hashes sorted JSON of the input for a reproducible fingerprint; disallows NaN/Infinity. This is an input hash, not a code-version hash.
149|Includes the full input snapshot and Step 4's machine-selection record.
150|Includes original tooling context and the separately processed scenarios.
151|Retains the full Step 4 response for inspection and evidence tracing.
152|Declares a future Manufacturing Systems Engineer handoff. The connection explicitly does not exist yet.
153|Names the eventual planner destination and declares that no direct planner write occurs.
154|Lists identity fields the future handoff should preserve. This list does not itself create or validate all those IDs.
155|Adds instructions for the future consumer to select a scenario and resolve partial results before updating a flowline.
156|Warns that material retention and acceptance are different quantities; neither alone is a combined route yield.
157|States the single-operation scope and exclusions in the response.
158|Starts the limitations list: simulated calculations are not measured production observations.
159|Explains that completeness depends on available Step 4 models and explicit result contracts.
160|States that missing yield, losses, geometry and waste disposition are not silently filled here.
161|Finishes the response: alternative scenarios/resource models remain separate rather than being summed.
163|Defines the internal mapper/checker for one calculation scenario.
164|Indexes calculation results by request ID for efficient binding lookup.
165|Copies unresolved issues reported at operation level.
166|Checks for a top-level calculation error.
167|Includes that error among unresolved issues.
168|Creates empty lists for every standard output category.
169|Creates a mapping of target parameters to their validation results.
170|Creates a registry to detect reuse of the same result binding in disjoint material destinations.
171|Processes every output-contract entry.
172|Reads this entry's category.
173|Starts its result as unknown, with no quantity or provenance. Unknown does not mean zero.
174|Adds the record to its category, creating a custom category list if needed.
175|Checks whether the entry is explicitly not applicable.
176|Records the inapplicability and its rationale without inventing a numerical value.
177|Skips the remaining numerical processing for this entry.
178|Checks whether applicability itself is unresolved.
179|Records the supplied reason or a default explanation of unknown applicability.
180|Adds this unresolved entry to the issue list.
181|Moves to the next entry.
182|Splits @request_id.output into a calculation request ID and output name.
183|Finds the corresponding Step 4 result.
184|Checks that the result exists, has an accepted status and contains the named output.
185|Explains why the requested calculation output cannot be used.
186|If a result exists, copies its missing-input details into this record.
187|Adds the missing/invalid output to unresolved issues.
188|Leaves this result unknown and moves on.
189|Starts guarded conversion and contract checks; specified errors are captured below.
190|Applies duplicate-binding protection to these disjoint material destinations.
191|Looks up whether this exact binding was already used in one of those destinations.
192|Handles a detected duplicate binding.
193|Rejects reuse of the same calculated output across disjoint destinations. It does not prove that differently named outputs never overlap physically.
194|Registers this binding as used, before subsequent validation checks.
195|Checks for acceptance-related or ambiguous output names being used as material retention.
196|Rejects that naming/basis mismatch.
197|Applies acceptance-yield-specific checks.
198|Checks for retention or ambiguous yield_fraction outputs masquerading as acceptance.
199|Rejects retention-to-acceptance substitution.
200|For output names ending in _mass or _count, checks agreement with yield_basis.
201|Rejects a detectable mismatch between mass-based and count-based acceptance.
202|Checks whether a rejected_* output is being assigned directly to scrap.
203|Rejects automatic reject-to-scrap classification; rejects may have a different disposition.
204|Retrieves the structured calculated quantity.
205|Applies fraction checks to retention and acceptance.
206|Delegates validation of a dimensionless fraction in [0, 1] to Step 4. No 100% default is supplied.
207|For processing time, requires time dimensions and a nonnegative value through Step 4.
208|For energy, requires energy dimensions and a nonnegative value through Step 4.
209|Delegates conversion into the contract's requested unit using the identity quantity operation.
210|Copies the Step 4 status and converted quantity into the record, and begins its evidence record.
211|Records the responsible calculation program and request ID.
212|Records the output name, physical model and whether the model is registered or otherwise labelled.
213|Preserves equation(s) and the numerical parameters used.
214|Preserves assumptions and upstream lineage.
215|Preserves validation results and the unit-conversion record.
216|Completes provenance with the machine identity and any provisional model file.
217|Reads an optional target-parameter name to validate against.
218|Only checks a target here when the result represents an outgoing state and has that mapping.
219|Retrieves the named target requirement from the original request.
220|Rejects a target mapping whose parameter does not exist.
221|Delegates numerical comparison to Step 4, defaulting to at_least. The validator also supports equal and conservative range checks.
222|Attaches the comparison to this individual output record.
223|Indexes the comparison by target parameter for completeness checking.
224|Checks whether the comparison actually supports the target.
225|Marks an unmet or uncertain target as unresolved, even when a numerical output was calculated.
226|Catches the listed contract, type, key and arithmetic errors in this block.
227|Withdraws the usable quantity and returns its status to unknown.
228|Preserves the error message as the reason. Earlier provenance may still be present.
229|Adds the entry-specific problem to the unresolved list.
230|Checks every standard category, including those not mentioned in the contract.
231|Detects categories with no output record.
232|Adds an explicit unknown placeholder instead of zero or a fabricated estimate.
233|Marks the missing category contract as unresolved.
234|Visits every numerical parameter declared in target_output.
235|Checks whether an outgoing result actually validated that target parameter.
236|Marks unvalidated target parameters as unresolved.
237|Reads Step 4's machine-selection information.
238|Detects machine replacement when the request supplied tooling.
239|Requires tooling compatibility/rebinding review; the old setup is not assumed valid on the replacement machine.
240|Collects calculation requests whose statuses are outside the accepted success set.
241|Visits each unsuccessful calculation result.
242|Adds its missing requirements to the unresolved list.
243|Checks specifically for physical validation failure.
244|Adds a clear physical-validation failure message with the request ID.
245|Collects results containing an explicit mass_closure validation field.
246|Reports mass balance passed only when closure checks exist and every one reports passed.
247|Otherwise distinguishes failed/uncertain closure from closure that was never calculated.
248|Checks whether mass closure is still unsupported.
249|Adds incomplete mass balance to unresolved issues.
250|Flattens all category records for status checks; this does not add their numerical quantities.
251|Detects mapped results using provisional model estimates.
252|Detects mapped results using conditional estimates.
253|Marks the scenario partial for unresolved/failed/unknown results; otherwise provisional, conditional or calculated for the declared contract.
254|Starts the scenario response with identity, status and categorized outputs.
255|Reports unresolved machine compatibility when Step 4 lists open checks; otherwise directs the reader to Step 4's selection record.
256|Preserves those open compatibility checks.
257|Explicitly warns that numerical completion does not establish machine/tool suitability.
258|Starts the outgoing-state object using the target state's identifier.
259|Includes only calculated output properties from the mapped outgoing category.
260|Includes numerical target comparison results.
261|Preserves the original requested state separately from calculated properties.
262|Warns that desired geometry or material condition is not automatically achieved just because it was requested.
263|Adds the material-balance status and scenario-level assumptions.
264|Builds completeness information, removing duplicate issue messages while keeping their order.
265|Flags provisional and conditional mapped outputs explicitly.
266|Lists categories with no unknown record. Not-applicable categories count as resolved; target suitability still needs its separate checks.
267|States explicitly that this response has not performed aggregation.
270|Defines the command-line entry point.
271|Creates an argument parser using the module documentation as help text.
272|Requires an input JSON file path as a positional argument.
273|Requires an --output file path.
274|Adds opt-in --online mode for bounded local AI, evidence retrieval and machine reselection; otherwise offline.
275|Reads and validates command-line arguments.
276|Prevents the output file from overwriting the input file at the same resolved path.
277|Starts with no custom engine, so default construction will be used unless online mode is requested.
278|Enters the optional online setup branch.
279|Lazily imports the configured Ollama model helper and Ollama model adapter.
280|Imports existing machine discovery only for online mode.
281|Imports the machine-evidence retrieval component.
282|Loads the configured process model connection; it may be absent.
283|Applies resource settings when that connection exists.
284|Sets a 4096-token context and two CPU threads for the configured model.
285|Requests that Ollama keep the configured model loaded for 60 seconds after use.
286|Configures Qwen3 4B fallback with 4096 context tokens, a 1536-token generation budget and 90-second timeout. Construction is not itself a successful model run.
287|Limits fallback generation to two CPU threads; this does not impose a hard RAM limit.
288|Places online Step 4 artifacts under the output directory's step4 folder.
289|Starts construction of the online Step 4 engine, supplying the configured context model.
290|Provides bounded discovery (two pages/two queries per configured component) only if the configured model exists.
291|Enables network evidence retrieval and permits one machine-reselection round.
292|Enables Qwen fallback with one generation attempt and a 90-second timeout.
293|Sets the online engine's provisional-model storage directory.
294|Creates the operation agent, using the online engine if one was configured.
295|Reads JSON (accepting a UTF-8 byte-order mark), parses it and runs the simulation. File/JSON/input exceptions are not globally caught here.
296|Creates the output directory and missing parents if necessary.
297|Writes readable UTF-8 JSON, preserving non-ASCII characters and rejecting NaN/Infinity.
298|Prints a small JSON summary containing status, operation ID and output path.
301|Runs the CLI only when this file is executed directly, not merely imported.
302|Calls main() to parse arguments and run the command-line workflow.
'''

SECTIONS = [
    (1,24,'Setup & vocabulary','setup','Shared names and imported capabilities.'),
    (25,30,'Text validation','prepare','Small input guard used throughout prepare().'),
    (31,63,'Operation and machine input','prepare','Validate and copy identities, states and machine context.'),
    (64,97,'Measurement namespaces','prepare','Keep incoming, target and tool observations distinct and traceable.'),
    (98,126,'Result contract','prepare','Declare which calculated outputs should populate the operation result.'),
    (127,133,'Construct the agent','step4','Set up Step 4 and unit conversion; offline by default.'),
    (134,145,'Execute one operation','step4','Delegate physics and process each returned scenario separately.'),
    (146,162,'Response and future handoff','handoff','Retain provenance and declare a future connection without calling it.'),
    (163,188,'Resolve output bindings','validate','Find usable Step 4 outputs; keep missing outputs unknown.'),
    (189,216,'Check and trace quantities','validate','Separate yield meanings, convert units and preserve evidence.'),
    (217,249,'Target and completeness checks','validate','Check targets, machine replacement and explicit material closure.'),
    (250,269,'Publish scenario result','output','Return categorized outputs, assumptions and remaining issues.'),
    (270,293,'CLI and optional online mode','cli','Bound model/discovery work when explicitly enabled.'),
    (294,302,'Read → simulate → save','cli','Load one JSON request, simulate it and write the result.')
]

def build():
    raw = SOURCE.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if EXPECTED_SHA256 and digest != EXPECTED_SHA256:
        raise ValueError('Source changed: review line annotations before rebuilding this guide.')
    lines = raw.decode('utf-8-sig').splitlines()
    notes = {int(n): text for n,text in (row.split('|',1) for row in NOTES.strip().splitlines())}
    assert len(lines) == 302
    assert all(i in notes or not s.strip() for i,s in enumerate(lines,1)), 'Missing line explanation'
    assert set(notes) <= set(range(1,len(lines)+1))
    sections=[]
    for start,end,title,kind,purpose in SECTIONS:
        rows=[]
        for n in range(start,end+1):
            code=lines[n-1]
            explanation=notes.get(n,'Blank line: visually separates code blocks; it has no runtime effect.')
            rows.append(f'<article class="line {"blank" if not code.strip() else ""}" id="L{n}"><a class="ln" href="#L{n}" aria-label="Line {n}">{n}</a><pre><code>{html.escape(code) or " "}</code></pre><p>{html.escape(explanation)}</p></article>')
        sections.append(f'<section class="code-section {kind}" id="S{start}"><h2>{html.escape(title)} <small>Lines {start}–{end}</small></h2><p class="purpose">{purpose}</p>{"".join(rows)}</section>')
    nav=''.join(f'<a href="#S{a}">{a}–{b} · {title}</a>' for a,b,title,_,_ in SECTIONS)
    template=Path(__file__).with_name('operation_code_map_template.html').read_text(encoding='utf-8')
    document=template.replace('%%SECTIONS%%',''.join(sections)).replace('%%NAV%%',nav).replace('%%HASH%%',digest)
    output=ROOT/'docs'/'universal_operation_agent_code_map.html'
    output.write_text(document,encoding='utf-8')
    assert len(re.findall(r'id="L\d+"',document)) == len(lines)
    print(json.dumps({'output':str(output),'source_lines':len(lines),'explained_nonblank_lines':len(notes),'source_sha256':digest,'bytes':output.stat().st_size}))

if __name__ == '__main__':
    build()
