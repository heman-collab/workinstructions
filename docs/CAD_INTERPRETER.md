# Universal CAD Interpreter

`universal_cad_interpreter.py` is a standalone, offline geometry interpreter. It does not change
the existing BOM pipeline, generate routes, or evaluate machines.

Install the optional dependency with `python -m pip install -r requirements-cad.txt`.
Run `python universal_cad_interpreter.py input.step --output cad.json`.
The old `cad_interpreter.py` command and `interpret_step` import remain compatible.
Run checks with `python -m pytest tests/test_cad_interpreter.py tests/test_universal_cad_interpreter.py -q`.

Universal means the interpreter is not limited to plates, holes, a product family,
or only solids. The current file adapter still accepts STEP/STP only. Unsupported
formats fail explicitly. Native CAD formats and meshes require separate adapters.
`interpret_geometry(shape)` accepts a CadQuery/Open CASCADE shape directly;
callers must supply millimetre-normalized geometry.

## Contract

The JSON includes the source SHA-256, normalized units, assembly hierarchy, part
definitions, positioned instances, and geometry for each definition. The importer
uses CadQuery's XCAF assembly reader; ordinary single-part files use its geometry
reader. In the latter case names are explicitly marked as filename-derived.
Transforms are row-major 4x4 local-to-world matrices; translations are in mm.
Face/edge measurements are in the definition's local coordinate system. Instance
bounds are in world coordinates. Imported shared shape identities are reused;
separately exported identical geometry is not automatically treated as one BOM part.
IDs are deterministic for the same file/importer, but not across file revisions.
The schema is `stonair-universal-cad-interpretation-7`.

Geometry contains solid/shell counts, validity, closed-shell checks, loose-face
counts, envelopes, volume, area, face types, edge types and lengths, and face-edge
adjacency. Analytic planes, cylinders, cones, spheres and tori include additional
parameters. Cylindrical surface normals distinguish inward cavity surfaces from
external surfaces. Each candidate links to its source face. Arbitrary surfaces
remain identified by surface type; no manufacturing feature is invented. B-spline
and Bezier surfaces expose degrees, pole counts, rationality and periodicity.
Trimmed faces expose boundary loops and parameter bounds. Edges carry five sampled
positions for inspection (not an exact replacement for their underlying curves).
Vertices include coordinates. Points, curves, open surfaces, solids and mixtures
are classified separately. Loose curves/points in mixed bodies prevent a misleading
complete-volume result.

`interpretation_status` separates observation success from eligibility for solid
volume calculations. Valid curves and surfaces can have complete geometry
observations while their legacy `status` still requests geometry review for solid
calculations. Optional measurement failures are listed under `issues`; failed
part interpretation returns a diagnostic and no volume instead of invented data.
A failure in core shape analysis may leave that part with diagnostics only.

`geometry_ready` means measurable closed solid geometry, not engineering approval.
Open or mixed surface models return `requires_geometry_review` and no aggregate
volume. Malformed/unreadable files produce a nonzero CLI exit and do not overwrite
the requested result. Kernel errors propagate rather than producing success data.

Net volume already includes modeled holes. Assembly volume is the sum across
instances, not the union: overlapping parts can double-count occupied space.
Material, mass and BOM links remain null. Material/density must come from explicit
evidence before computing mass. Bounds do not establish manufacturing thickness.

## Remaining interpretation work

This implementation supplies geometric evidence. General complex-hole recognition,
freeform/drafted/island pocket recognition, general curved blends, thread classification, PMI/tolerances,
cross-revision identity and confirmed BOM matching remain future work. The
existing route generator can be connected in a separate change once its input
contract is agreed. Machine evaluation remains a separate program.

## Individual hole recognition

`cad_hole_recognition.py` groups connected coaxial inward cylindrical faces within
one owning solid. A shared two-neighbor planar/conical transition can associate
stepped segments. Separate coaxial cavities are not
merged by axis alone. Output retains the original face candidates and adds
`hole_features`, `hole_counts`, and instance-weighted summary counts.

Confirmed features require a valid closed owning solid, two complete concentric
circular rim boundaries and a complete cylindrical wall area. Parametric seams
are excluded. Planar endpoint membership and solid-point classification establish
openings or flat bottoms. Complete coaxial conical tips with material beyond the
apex can establish conical blind bottoms. Two verified openings classify a through
bore; one opening and one material bottom classify a blind hole. Each feature
records supporting faces, axis, diameters, cylindrical length and axial depth
(including a conical tip where present). Depth is not cutting-tool travel.

Intersections, incomplete walls, side slots, off-axis transitions, oblique mouths, split
complex endpoints, closed internal voids, missing solids and kernel failures stay
unresolved with reasons. The fixed 0.00001 mm positional recognition tolerance
is coupled with minimum-size checks; it is not a manufacturing tolerance.
Counts describe geometric bores, including washers/tubes/bearing envelopes, and
do not establish manufacturing process or production readiness.

Run `python -m pytest tests/test_cad_hole_recognition.py
tests/test_cad_interpreter.py tests/test_universal_cad_interpreter.py -q` on one line.

### Stepped profiles, counterbores and countersinks

The extended recognizer checks a complete coaxial sequence of cylindrical and
conical segments. Each wall must have complete concentric circular boundaries,
the expected analytic area and compatible owning-solid topology. Diameter steps
require complete perpendicular annular shoulders. Disconnected, overlapping,
interrupted or off-axis profiles are not confirmed. A planar annulus whose outer
boundary borders an inward cavity wall is an internal shoulder, not an exterior
mouth, even if its centre is empty.

Termination remains `classification: through | blind | unresolved`.
`profile_type` separately describes `straight`, `counterbore`, `countersink`,
`stepped`, `compound`, or `unresolved`. An enlarged entrance cylinder with a
perpendicular shoulder and smaller next cylinder is a counterbore. An inward
conical entrance widening toward an opening is countersink geometry; this does
not establish a fastener standard, purpose or machining process. Three or more
distinct cylindrical diameters retain a stepped profile label. Geometry that is
indistinguishable from a chamfer is reported as countersink geometry without
claiming design intent.

Complex features contain `segments`, `entrance_features`, `shoulder_face_ids`
and supporting face references. Segments report axial limits and end diameters;
entrances report counterbore depth/diameters or countersink axial depth and
included angle. A profile may have entrance features at both ends. Unsupported
split/complex transitions stay unresolved rather than guessed. Summary profile
counts are instance-weighted separately from through/blind termination counts.

## Pockets, slots, fillets and chamfers

`cad_surface_features.py` adds `surface_features` to each part and instance-weighted
`surface_feature_counts_by_instance` to the summary. Every record includes a kind,
recognized/unresolved status, supporting face references, evidence or failure
reason, and an explicit statement that manufacturing process/design intent is
not inferred. Measurements use local part coordinates and millimetres.

Confirmed scope:

- Rectangular flat-bottom blind pockets: complete perpendicular inward walls,
  equal depth, untrimmed floor, one planar open mouth, material below the floor,
  and an unobstructed cavity. Reports length, width, depth, floor and wall IDs.
- Capsule slots: two equal semicircular ends and two parallel straight sides,
  blind or through. Reports width, total end-to-end length, depth and mouths.
  Rectangular recesses are called pockets rather than guessing slot intent.
- Cylindrical constant-radius fillets/rounds: tangency to two nonparallel planar
  supports, complete strip area and equal straight boundary lengths. Reports
  radius, length and concave/convex type. Capsule ends are not counted as fillets.
- Planar chamfer-like bevels: strip between orthogonal support planes with
  oblique matching normals, parallel equal-length boundaries and complete area.
  The bevel must be smaller than both support faces to avoid inverted support
  recognition. Reports face width, offsets, length and angles. A bevel can be
  geometrically indistinguishable from an intentionally sloped design face;
  recognition does not establish the original CAD feature history.

Open-ended slots, arbitrary polygon/drafted pockets, island/perforated floors,
branched cavities and trimmed blends are not confirmed. Toroidal blend candidates
remain unresolved pending curved-support tangency analysis. General spline
surfaces are not automatically called fillets. Unsupported geometry may yield
an unresolved candidate or no candidate when a feature cannot be established.
Surface-feature status is distinct from solid geometry validity.

Tests: `tests/test_cad_surface_features.py`, alongside the existing three CAD
test modules. No BOM, route selection or machine evaluation is invoked.

## Rectangular channels and geometry coverage

Rectangular through-openings are recognized as `rectangular_channel`, separately
from pockets and slots. The two aligned rectangular mouths and four planar,
inward-facing walls establish one feature. Outputs include cross-section width
and height, axial length, two mouth references and side-wall apertures. Closed
side apertures are accounted for in the prismatic envelope area and reported
separately; an interrupted outer wall boundary is not accepted as a closed
channel. Stock origin or machining process is not inferred.

`revolved_surface` records describe surfaces of revolution without calling them
fillets. A circular generating curve reports its radius and distance to the
rotation axis. If its centre lies on the axis and its plane contains the axis,
the geometric role is `spherical_patch`. Other revolution surfaces retain a
generic geometric description. Component purpose remains unclassified, even
when a file name describes a cable. These are explicitly marked
`interpretation_level: geometry_description`.

Each part has `feature_coverage`, with an entry for every face and a disjoint
partition into:

- `recognized_feature`: primary member of a recognized geometric feature.
- `unresolved_candidate`: candidate exists but recognition was inconclusive.
- `geometry_description_only`: geometry described without a feature-role claim.
- `unclassified_feature_role`: no feature role assigned. This includes ordinary
  exterior/support faces as well as unsupported geometry; it is not necessarily
  a defect or a missing manufacturing feature.

Feature references are retained even if a face participates in multiple
candidates. Supporting/mouth faces do not become classified merely because a
feature references them as evidence. Priority for shared primary members is
recognized, unresolved, descriptive. Totals are instance-weighted in
`feature_role_face_coverage_by_instance`. These counts cover faces, not inferred
design history. Zero unresolved candidates and zero recognized features must
never be interpreted as complete recognition or proof of feature absence.

Additional checks: `tests/test_cad_coverage_channels.py`.

## Exterior forms and ordinary boundary labels

`cad_external_forms.py` uses geometry and topology, never component names or
part-number-specific rules. `external_forms` records:

- Outward cylindrical surfaces with diameter, axis and axial extent. Complete
  cylinders are distinguished from trimmed patches; patches remain geometry-only
  descriptions. A cylinder is not automatically called a shaft or screw shank.
- Regular hexagonal heads with six planar flats, parallel caps and a smaller
  concentric external cylindrical shank. Includes height, across-flats and
  across-corners sizes. A standalone hexagonal prism or off-axis shank is not
  confirmed as a hex head.
- Planar shoulders between two coaxial external cylindrical diameters or the
  verified hex head and its shank. Washer ends and inward bores are excluded.
- Orthogonal L-shaped prismatic profiles from matching end-section occupancy
  and areas. Includes leg extents, thicknesses and extrusion length, independent
  of orientation. No sheet-metal bending, machining or welding process is implied.

`face_labels` separately records feature-support boundary references and planar
exterior supporting boundaries where the solid lies behind the plane. Support
means geometric evidence, not assembly contact, bearing load or a machining task.
Coverage adds `boundary_labeled`, ranked after recognized features, unresolved
candidates and geometry-only descriptions. Ordinary boundary labeling does not
turn a plain box into a set of manufacturing features or establish complete
design-history recovery. Counts of forms and face coverage are separate: one
hex head spans multiple faces, and one face can support multiple observations.

Checks: `tests/test_cad_external_forms.py`, plus the previous five CAD test modules.
