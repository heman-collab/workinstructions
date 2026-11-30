# Feature capability rules (step 06)

`backend/domain_packs/mechanical/process_capabilities.json` now has file version 2
and a separate `feature_routing` ruleset. Its existing `capabilities` array is
unchanged. The legacy planner reads only that original array. Step 07 now offers
the separate `plan_feature_capabilities` entry point to enforce feature rules.
The existing BOM workflow still uses its original planner.

The 13 new candidate rules describe full external cylinders, straight through
and blind holes, single counterbore profiles, pockets, slots, hex heads, two
shoulder forms, L profiles, fillets and chamfers. They are authored candidate
methods, not proof that a part can be manufactured or independently approved
engineering standards. Every rule records material families, stock forms,
required feature dimensions, prerequisites and limits.

Future consumption must apply the global prerequisites and the per-rule checks.
Missing checks stay unresolved, never true by default. Rules require an explicit
transformation need. Features declared already present in stock retain coverage
evidence without a creation operation. Unknown feature state produces a question;
incompatible nominal stock is rejected. Proposed stock must be confirmed before
the scenario becomes an established basis.

Geometric selectors matter: a complete cylinder is different from a trimmed
cylindrical patch. Straight holes are distinct from stepped or compound profiles.
Counterbore rules currently require one entrance and an absent pilot hole; they
must not redrill an existing pilot. Shoulder variants have separate rules. An
L-profile rule proposes milling billet/preform and does not infer bending history.

Explicit unsupported cases include creating rectangular channels, stepped holes,
countersinks, compound bore profiles, revolved geometry descriptions and joining
without joint requirements. Hollow stock may already contain a channel, but tube
form alone does not establish conformity to the target. No complete washer or
bolt route is selected by part name, and no thread is inferred from a hex head.

The listed operation order describes the local method only. Stock preparation,
cross-feature dependencies, workholding, setup changes, tolerances, material
grade qualification and machine capacity still need validation. Step 08 owns
manufacturing sequencing; machine qualification remains separate.

Tests validate rule schemas against step 05, positive and negative catalogue
cases, legacy-array preservation and unchanged existing-planner behavior.
Fixture lookups are test-only; step 07 adds runtime enforcement tests in
`test_feature_capability_planner.py`.

Run: `python -m pytest tests/test_feature_capability_rules.py -q`.
