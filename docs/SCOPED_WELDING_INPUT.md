# Scoped welding input (node 10)

The engineering JSON editor accepts a `welding` object conforming to
`/api/workflow/welding/schema`. `work_instruction.welding_input_bridge`
transports that object to the existing `wi_joint_rules` owner. Do not also
supply `owners.wi_joint_rules.request.specifications` in the same run.

Supply a versioned `WeldingInput` with:

- `connections`: the exact current connection-result reference.
- `procedure_template`: the native `ProcedureDeclaration`, preserving its source
  hashes, field evidence, proposed/declared states and qualification gaps.
- `method_status`: the status of the supplied welding declaration.
- `scopes`: explicit joint IDs, query IDs, physical occurrence IDs and evidence
  for each selected weld scope. Query endpoints must cover exactly those members.

The existing runtime reference syntax is supported. For example,
`{"$record":"wi_interfaces"}` binds the current connection result and
`{"$record":"input_record"}` references the immutable submitted input package.
To bind declarations embedded in that package, use source ID `engineering-inputs`
and `{"$ref":"input_record.revision"}` for both source revision and content hash.
Retain original external evidence separately; do not relabel it as captured input.
An explicit saved connection reference is also accepted and rejects stale results.

Each generated specification has a joint-specific identity and a revision derived
from the full supplied record fingerprint. The procedure target is narrowed to
that joint. Applicability and qualification are preserved, never inferred from
CAD contact. An unscoped template must have unresolved applicability. A procedure
already scoped to named joints cannot be assigned to another joint.

This adapter produces declarations for native assessment, not validated welds.
Intended behavior, complete requirement scope and tooling remain unresolved;
the native owner reports those gaps. Fully authored specifications still use the
existing explicit specifications interface. Competing entry paths are rejected.

For Conveyor A, the saved global proposal remains unqualified. Reviewed joint
locations/lengths, preparation and procedure evidence are still needed. The
integration adds the missing interface without inventing these inputs. No new
full conveyor run or production instruction is claimed by the integration tests.
