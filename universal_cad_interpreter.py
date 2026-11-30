"""Universal CAD Interpreter: geometry evidence for parts and assemblies.

Install requirements-cad.txt; run python universal_cad_interpreter.py input.step --output cad.json.
IDs identify this file revision only. Geometry is measured in millimetres.
Current file adapter: STEP. Universal geometry handling does not mean all file formats.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path


def _xyz(value):
    return [value.X(), value.Y(), value.Z()]


def _bounds(shape):
    b = shape.BoundingBox()
    return {"min": [b.xmin, b.ymin, b.zmin],
            "max": [b.xmax, b.ymax, b.zmax], "size": [b.xlen, b.ylen, b.zlen]}


def _curve_samples(edge):
    # Parameter sampling avoids repeatedly solving arc length on complex splines.
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    curve = BRepAdaptor_Curve(edge.wrapped)
    start, end = curve.FirstParameter(), curve.LastParameter()
    if not (math.isfinite(start) and math.isfinite(end)):
        raise ValueError("Cannot sample an unbounded curve")
    return [_xyz(curve.Value(start + t * (end-start))) for t in (0, .25, .5, .75, 1)]


def _feature_coverage(records, holes, surface_features, external_forms=(), face_labels=()):
    """Every face gets a feature-role status; supporting faces are not consumed."""
    rows=[]
    for face in records:
        links=[]
        for feature in holes:
            if face['id'] in feature['face_ids']:
                links.append((feature['id'],'recognized_feature' if feature['classification']!='unresolved' else 'unresolved_candidate'))
        for feature in list(surface_features)+list(external_forms):
            if face['id'] in feature['face_ids']:
                status=('unresolved_candidate' if feature['status']!='recognized' else
                        'geometry_description_only' if feature.get('interpretation_level')=='geometry_description' else 'recognized_feature')
                links.append((feature['id'],status))
        label=next((r for r in face_labels if r['face_id']==face['id']),None)
        if label:links.extend((i,'boundary_labeled') for i in label['supporting_feature_ids'])
        if label and not label['supporting_feature_ids']:links.append(('boundary_label','boundary_labeled'))
        priority=['recognized_feature','unresolved_candidate','geometry_description_only','boundary_labeled']
        state=next((s for s in priority if any(status==s for _,status in links)),'unclassified_feature_role')
        rows.append({'face_id':face['id'],'surface_type':face['surface'],'status':state,
                     'feature_ids':[i for i,_ in links if i!='boundary_label'],
                     'boundary_roles':label['roles'] if label else [],
                     'reason':{'recognized_feature':'Face is a primary member of recognized geometric feature(s)',
                               'unresolved_candidate':'Candidate exists but recognition checks did not establish its role',
                               'geometry_description_only':'Geometric shape described; engineering/manufacturing role is not inferred',
                               'boundary_labeled':'Ordinary geometric exterior/support boundary labeled; not a manufacturing feature',
                               'unclassified_feature_role':'No supported feature role assigned; this may be an ordinary exterior/support face or unsupported geometry'}[state]})
    counts=dict(Counter(r['status'] for r in rows))
    return {'scope':'face-level feature roles; not a claim that every design feature has been recovered',
            'total_faces':len(rows),'counts':counts,'faces':rows,
            'complete_role_assignment':bool(rows) and counts.get('recognized_feature',0)==len(rows),
            'zero_detected_means':'No features recognized under current rules; not proof of geometric absence'}


def _geometry(shape, identity):
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    faces = shape.Faces()
    edges = shape.Edges()
    issues = []
    face_edges = [f.Edges() for f in faces]
    edge_records = []
    neighbors = {i: set() for i in range(len(faces))}
    for ei, edge in enumerate(edges, 1):
        owners = [i for i, items in enumerate(face_edges)
                  if any(edge.isSame(e) for e in items)]
        for i in owners:
            neighbors[i].update(j for j in owners if j != i)
        row = {"id": f"{identity}:e{ei}", "face_ids": [f"{identity}:f{i+1}" for i in owners]}
        _optional(row, "curve", edge.geomType, issues)
        _optional(row, "length_mm", edge.Length, issues)
        _optional(row, "sample_points_mm", lambda: _curve_samples(edge), issues)
        row["sampling_basis"] = "five uniformly spaced curve parameters; not equal arc length"
        edge_records.append(row)
    records, candidates = [], []
    for i, face in enumerate(faces):
        fid = f"{identity}:f{i+1}"
        kind = face.geomType()
        adaptor = BRepAdaptor_Surface(face.wrapped)
        row = {"id": fid, "surface": kind, "area_mm2": face.Area(),
               "edge_ids": [e["id"] for e in edge_records if fid in e["face_ids"]],
               "adjacent_faces": [f"{identity}:f{j+1}" for j in sorted(neighbors[i])],
               "wire_count": len(face.Wires())}
        _optional(row, "bounds_local_mm", lambda: _bounds(face), issues)
        _optional(row, "parameter_bounds", lambda: [adaptor.FirstUParameter(), adaptor.LastUParameter(),
                                                     adaptor.FirstVParameter(), adaptor.LastVParameter()], issues)
        row["boundary_loops"] = [
            {"edge_ids": [e["id"] for e, kernel_edge in zip(edge_records, edges)
                          if any(kernel_edge.isSame(wire_edge) for wire_edge in wire.Edges())],
             "closed": wire.Closed()} for wire in face.Wires()]
        if kind == "PLANE":
            plane = adaptor.Plane()
            row.update(origin_mm=_xyz(plane.Location()),
                       normal=list(face.normalAt().toTuple()))
        elif kind == "CYLINDER":
            cylinder = adaptor.Cylinder()
            axis = cylinder.Axis()
            u = (adaptor.FirstUParameter() + adaptor.LastUParameter()) / 2
            v = (adaptor.FirstVParameter() + adaptor.LastVParameter()) / 2
            point = cq.Vector(adaptor.Value(u, v))
            direction = cq.Vector(*_xyz(axis.Direction()))
            delta = point - cq.Vector(*_xyz(axis.Location()))
            radial = delta - direction.multiply(delta.dot(direction))
            sign = face.normalAt(point).dot(radial)
            orientation = "inward" if sign < -1e-9 else "outward" if sign > 1e-9 else "unresolved"
            row.update(radius_mm=cylinder.Radius(), diameter_mm=2*cylinder.Radius(),
                       axis_origin_mm=_xyz(axis.Location()), axis_direction=_xyz(axis.Direction()),
                       radial_orientation=orientation,
                       angular_span_rad=adaptor.LastUParameter()-adaptor.FirstUParameter())
            candidates.append({"kind": "cylindrical_cavity_surface" if orientation == "inward"
                               else "external_cylindrical_surface" if orientation == "outward"
                               else "cylindrical_surface", "face_ids": [fid],
                               "diameter_mm": 2*cylinder.Radius(),
                               "termination": "unresolved", "status": "geometric_candidate"})
        elif kind == "CONE":
            cone = adaptor.Cone()
            row.update(semi_angle_rad=cone.SemiAngle(), reference_radius_mm=cone.RefRadius())
        elif kind == "SPHERE":
            row.update(radius_mm=adaptor.Sphere().Radius())
        elif kind == "TORUS":
            torus = adaptor.Torus()
            row.update(major_radius_mm=torus.MajorRadius(), minor_radius_mm=torus.MinorRadius())
        elif kind in {"BSPLINE", "BEZIER"}:
            _optional(row, "spline", lambda: {
                "u_degree": adaptor.UDegree(), "v_degree": adaptor.VDegree(),
                "u_pole_count": adaptor.NbUPoles(), "v_pole_count": adaptor.NbVPoles(),
                "u_rational": adaptor.IsURational(), "v_rational": adaptor.IsVRational(),
                "u_periodic": adaptor.IsUPeriodic(), "v_periodic": adaptor.IsVPeriodic()}, issues)
        row["interpretation"] = ("analytic_surface" if kind in {"PLANE", "CYLINDER", "CONE", "SPHERE", "TORUS"}
                                 else "freeform_surface" if kind in {"BSPLINE", "BEZIER"}
                                 else "general_surface; manufacturing meaning unresolved")
        records.append(row)

    solids = shape.Solids()
    closed = bool(solids) and all(s.Closed() for solid in solids for s in solid.Shells())
    # Loose surfaces must not silently disappear from a mixed solid/surface model.
    solid_faces = [f for solid in solids for f in solid.Faces()]
    loose_faces = sum(not any(f.isSame(sf) for sf in solid_faces) for f in faces)
    surface_edges = [e for face in faces for e in face.Edges()]
    loose_edges = sum(not any(e.isSame(se) for se in surface_edges) for e in edges)
    edge_vertices = [v for e in edges for v in e.Vertices()]
    loose_vertices = sum(not any(v.isSame(ev) for ev in edge_vertices) for v in shape.Vertices())
    valid = shape.isValid()
    volume = sum(s.Volume() for s in solids) if valid and closed and not (loose_faces or loose_edges or loose_vertices) else None
    if volume is not None and (not math.isfinite(volume) or volume <= 0):
        volume = None
    categories = (["solid"] if solids else []) + (["surface"] if loose_faces else []) + (["curve"] if loose_edges else []) + (["point"] if loose_vertices else [])
    from cad_hole_recognition import recognize_holes
    holes = recognize_holes(shape, records, edge_records, identity)
    from cad_surface_features import recognize_surface_features
    surface_features = recognize_surface_features(shape, records, edge_records, identity)
    from cad_external_forms import recognize_external_forms
    external_forms,face_labels=recognize_external_forms(shape, records, edge_records, holes, surface_features, identity)
    for candidate in candidates:
        feature = next((h for h in holes if candidate['face_ids'][0] in h['face_ids']), None)
        if feature:
            candidate.update(hole_feature_id=feature['id'], termination=feature['classification'])
    return {"valid": valid, "geometry_class": "mixed" if len(categories) > 1 else categories[0] if categories else "empty",
            "geometry_categories": categories, "issues": issues,
            "loose_edge_count": loose_edges, "loose_vertex_count": loose_vertices,
            "closed_solids": closed, "loose_face_count": loose_faces,
            "solid_count": len(solids), "shell_count": len(shape.Shells()),
            "vertex_count": len(shape.Vertices()), "bounds_local_mm": _bounds(shape),
            "net_volume_mm3": volume, "surface_area_mm2": shape.Area() if faces else None,
            "vertices": [{"id": f"{identity}:v{i+1}", "position_mm": list(v.toTuple())}
                         for i, v in enumerate(shape.Vertices())],
            "surface_counts": dict(Counter(f["surface"] for f in records)),
            "faces": records, "edges": edge_records, "feature_candidates": candidates,
            "hole_features": holes,
            "surface_features": surface_features,
            "external_forms": external_forms, "face_labels": face_labels,
            "feature_coverage": _feature_coverage(records, holes, surface_features, external_forms, face_labels),
            "hole_counts": dict(Counter(h['classification'] for h in holes)),
            "status": "measured" if volume is not None and not issues else "requires_geometry_review",
            "interpretation_status": "complete_geometry_observations" if valid and not issues else "partial_geometry_observations",
            "volume_status": "measured" if volume is not None else "not_applicable_or_unresolved"}


def interpret_cad(path):
    """Return JSON-compatible geometry, definitions, and positioned occurrences."""
    import cadquery as cq
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Unsupported CAD format. Current file adapter accepts .step and .stp; other formats need separate adapters.")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    import_mode = "assembly"
    try:
        assembly = cq.Assembly.load(str(path), importType="STEP", unit="MM")
    except Exception as exc:
        if str(exc) != "Step file does not contain an assembly":
            raise ValueError(f"STEP import failed: {exc}") from exc
        try:
            shapes = cq.importers.importStep(str(path), unit="MM").vals()
            assembly = cq.Assembly(name=path.stem)
            for i, shape in enumerate(shapes, 1):
                assembly.add(shape, name=f"{path.stem}_{i}")
            import_mode = "single_part_geometry; names derived from filename"
        except Exception as fallback_exc:
            raise ValueError(f"STEP import failed: {fallback_exc}") from fallback_exc
    definitions, instances, hierarchy, known = [], [], [], []

    def visit(node, parent_id, parent_location, index_path):
        node_id = f"{digest}:node:{index_path}"
        location = parent_location * node.loc
        hierarchy.append({"id": node_id, "parent_id": parent_id, "name": node.name,
                          "kind": "assembly" if node.children else "part",
                          "placement_world": _transform(location)})
        for si, shape in enumerate(node.shapes):
            if not shape.Faces() and not shape.Edges() and not shape.Vertices():
                continue
            # Shared kernel identity, never just matching volume or bounding boxes.
            match = next((i for i, old in enumerate(known) if shape.isSame(old)), None)
            if match is None:
                match = len(known)
                known.append(shape)
                part_id = f"{digest}:part:{match+1}"
                definitions.append({"id": part_id, "name": node.name,
                                    "geometry": interpret_geometry(shape, part_id),
                                    "material": None, "mass_kg": None, "bom_row_id": None})
            part = definitions[match]
            world = shape.moved(location)
            instances.append({"id": f"{node_id}:shape:{si+1}", "node_id": node_id,
                              "part_id": part["id"], "name": node.name,
                              "placement_world": _transform(location),
                              "bounds_world_mm": _bounds(world)})
        for i, child in enumerate(node.children, 1):
            visit(child, node_id, location, f"{index_path}.{i}")

    visit(assembly, None, cq.Location(), "1")
    if not instances:
        raise ValueError("STEP contains no transferable geometry")
    counts = Counter(i["part_id"] for i in instances)
    for part in definitions:
        part["instance_count"] = counts[part["id"]]
    complete = all(p["geometry"]["status"] == "measured" for p in definitions)
    hole_counts = Counter()
    profile_counts = Counter()
    surface_feature_counts = Counter()
    coverage_counts = Counter()
    external_counts=Counter()
    for part in definitions:
        for hole in part['geometry'].get('hole_features', []):
            hole_counts[hole['classification']] += part['instance_count']
            profile_counts[hole.get('profile_type', 'unresolved')] += part['instance_count']
        for feature in part['geometry'].get('surface_features', []):
            surface_feature_counts[feature['kind']+':'+feature['status']] += part['instance_count']
        for status,count in part['geometry'].get('feature_coverage',{}).get('counts',{}).items():
            coverage_counts[status] += count*part['instance_count']
        for form in part['geometry'].get('external_forms',[]):
            external_counts[form['kind']+':'+form['status']]+=part['instance_count']
    return {"schema_version": "stonair-universal-cad-interpretation-7",
            "interpreter": "Universal CAD Interpreter", "supported_file_formats": ["STEP", "STP"], "source": {
                "file": str(path.resolve()), "sha256": digest, "import_mode": import_mode},
            "engine": {"name": "CadQuery / Open CASCADE", "version": cq.__version__},
            "units": {"length": "mm", "area": "mm2", "volume": "mm3",
                      "policy": "STEP declared units converted to millimetres by importer"},
            "status": "geometry_ready" if complete else "requires_geometry_review",
            "hierarchy": hierarchy, "parts": definitions, "instances": instances,
            "summary": {"part_definition_count": len(definitions), "instance_count": len(instances),
                        "hole_feature_counts_by_instance": dict(hole_counts),
                        "hole_profile_counts_by_instance": dict(profile_counts),
                        "surface_feature_counts_by_instance": dict(surface_feature_counts),
                        "feature_role_face_coverage_by_instance": dict(coverage_counts),
                        "external_form_counts_by_instance": dict(external_counts),
                        "feature_coverage_note": "Zero unresolved candidates is not complete recognition; inspect unclassified and geometry-description-only faces.",
                        "net_volume_sum_mm3": sum(p["geometry"]["net_volume_mm3"] * p["instance_count"]
                                                  for p in definitions) if complete else None},
            "limitations": [
                "IDs are revision-local; no cross-revision matching is claimed.",
                "Shared imported shape identities are reused; separately exported duplicates may remain separate definitions.",
                "Bounding boxes are axis-aligned envelopes, not stock dimensions or thickness.",
                "Hole recognition includes complete coaxial stepped profiles, counterbores and countersinks; intersecting, off-axis, incomplete and unsupported boundaries remain unresolved.",
                "Through bores include tube, washer and bearing openings; classification does not prove drilling or manufacturing history.",
                "Surface-feature recognition covers rectangular blind pockets, capsule slots, cylindrical edge blends and planar bevels; unsupported geometry remains unresolved. Design intent is not recovered.",
                "Rectangular through channels are geometric hollow sections, not inferred machined pockets or slots. Revolved surfaces receive geometric descriptions without manufacturing-role claims.",
                "Open-ended/drafted/island pockets, arbitrary freeform blends, threads, PMI and manufacturing history are not yet classified.",
                "Material, grade, temper, tolerances and stock state need BOM or drawing evidence.",
                "Volume already excludes modeled voids; assembly sum is not a Boolean union or interference check.",
                "BOM reconciliation, process route generation and machine evaluation are separate stages."]}


def _transform(location):
    transform = location.wrapped.Transformation()
    return [[transform.Value(row, col) for col in range(1, 5)] for row in range(1, 4)] + [[0, 0, 0, 1]]


def _optional(record, key, action, issues):
    try:
        value = action()
        json.dumps(value, allow_nan=False)
        record[key] = value
    except Exception as exc:
        record[key] = None
        issues.append({"entity_id": record["id"], "measurement": key,
                       "reason": str(exc) or type(exc).__name__})


def interpret_geometry(shape, identity="geometry"):
    """Interpret any CadQuery shape; caller must normalize geometry to mm first."""
    try:
        return _geometry(shape, identity)
    except Exception as exc:
        return {"status": "requires_geometry_review", "interpretation_status": "failed",
                "net_volume_mm3": None, "geometry_class": "unresolved",
                "issues": [{"entity_id": identity, "measurement": "geometry",
                            "reason": str(exc) or type(exc).__name__}]}


interpret_step = interpret_cad  # Compatibility with existing callers.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.step.resolve() == args.output.resolve():
        parser.error("Output must differ from STEP input")
    try:
        result = interpret_cad(args.step)
        payload = json.dumps(result, indent=2, allow_nan=False)
    except (ValueError, OSError, ImportError) as exc:
        parser.exit(2, f"CAD interpretation failed: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload, encoding="utf-8")
    print(json.dumps({"status": result["status"], **result["summary"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
