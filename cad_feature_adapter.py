"""Translate interpreter v7 geometry into requirements; never infer a process.

Features remain owned by their CAD definition. BOM links group instances, not
geometry: separately exported definitions are not assumed identical or merged.
"""
from copy import deepcopy
from math import isfinite, sqrt

from routing_requirements import build_requirements

VERSION = 'stonair-cad-feature-requirements-1'
COLLECTIONS = ('hole_features', 'surface_features', 'external_forms')
KINDS = {'pocket', 'slot', 'rectangular_channel', 'fillet', 'chamfer',
         'external_cylinder', 'hex_head', 'shoulder', 'L_profile'}
LENGTHS = set(('diameter radius depth width length height cylindrical_length axial_length '
              'axial_extent axial_depth cross_section_width cross_section_height '
              'across_flats across_corners inner_diameter outer_diameter outer_across_flats '
              'extrusion_length face_width diameter_start diameter_end').split())
LIST_LENGTHS = {'diameters_mm', 'section_leg_extents_mm', 'section_leg_thicknesses_mm'}


def _id(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError('IDs and source references must be nonempty trimmed strings')
    return value


def _vector(value, direction=False):
    if not isinstance(value, list) or len(value) != 3 or any(
        isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in value
    ) or (direction and sqrt(sum(v*v for v in value)) < 1e-12):
        raise ValueError('Invalid CAD coordinate or axis vector')


def adapt_part(part: dict, *, source_reference: str) -> dict:
    """Adapt one definition with native mm geometry. Preserve unsupported records.

    `source_reference` must identify the source CAD/interpreter artifact. No BOM
    values or manufacturing intent are fabricated. Coordinates remain in the
    definition-local frame; placements belong to instance links.
    """
    reference, pid = _id(source_reference), _id(part['id'])
    geometry = part['geometry']
    face_ids = [_id(f['id']) for f in geometry.get('faces', [])]
    if len(face_ids) != len(set(face_ids)):
        raise ValueError('Duplicate face IDs')
    faces = set(face_ids)
    features, observations, seen = [], [], set()

    def observation(owner, prop, value, kind='length', unit='mm'):
        return dict(observation_id=f'{owner}/{prop}', owner_id=owner, property=prop,
                    quantity_kind=kind, value=value, unit=unit,
                    status='measured' if value is not None else 'unresolved',
                    basis=None if value is not None else 'Measurement absent in CAD feature record',
                    evidence=[dict(source='cad', reference=reference, locator=f'{owner}/{prop}')])

    for collection in COLLECTIONS:
        for feature in geometry.get(collection, []):
            fid = _id(feature['id'])
            if fid == pid or fid in seen:
                raise ValueError('Duplicate feature ID')
            seen.add(fid)
            issues = []
            def validate_refs(obj):
                if isinstance(obj, dict):
                    for key, val in obj.items():
                        if key.endswith('face_id') and val is not None and val not in faces:
                            issues.append(f'Unknown supporting face: {val}')
                        elif key.endswith('face_ids'):
                            def check(v):
                                if isinstance(v, list):
                                    for x in v: check(x)
                                elif v not in faces: issues.append(f'Unknown face: {v}')
                            check(val)
                        elif key in ('axis_direction', 'axis_origin_mm'):
                            try: _vector(val, key == 'axis_direction')
                            except ValueError as exc: issues.append(str(exc))
                        else: validate_refs(val)
                elif isinstance(obj, list):
                    for val in obj: validate_refs(val)
            validate_refs(feature)
            if not feature.get('face_ids'):
                issues.append('Feature has no member faces')
            if collection == 'hole_features':
                recognized = feature.get('classification') in ('through', 'blind')
                kind = f"{feature['classification']}_hole" if recognized else 'unresolved_hole'
            else:
                kind = feature.get('kind', 'unknown')
                recognized = feature.get('status') == 'recognized' and kind in KINDS and feature.get('interpretation_level') != 'geometry_description'
            if geometry.get('valid') is not True:
                issues.append('Owning geometry is not valid')
            if not recognized:
                issues.append('Unresolved or unsupported geometric role')
            staged = []
            def measurements(obj, prefix=''):
                for key, val in obj.items():
                    prop = prefix + key
                    if key.endswith('_mm') and key[:-3] in LENGTHS:
                        staged.append(observation(fid, prop, val))
                    elif key in LIST_LENGTHS:
                        for n, v in enumerate(val):
                            staged.append(observation(fid, f'{prop}[{n}]', v))
                    elif key == 'included_angle_degrees':
                        staged.append(observation(fid, prop, val, 'angle', 'degree'))
                    elif key in ('segments', 'entrance_features'):
                        for n, v in enumerate(val): measurements(v, f'{prop}[{n}].')
            if recognized:
                try:
                    measurements(feature)
                    # Absent essential sizes are explicit unknowns, not omitted
                    # fields that could be mistaken for complete requirements.
                    required = ('depth_mm',) if collection == 'hole_features' else (
                        ('diameter_mm', 'axial_extent_mm') if kind == 'external_cylinder' else ())
                    for key in required:
                        if key not in feature:
                            staged.append(observation(fid, key, None))
                    if collection == 'hole_features' and not feature.get('diameters_mm'):
                        staged.append(observation(fid, 'diameters_mm[0]', None))
                    build_requirements(dict(part_id=pid, feature_ids=[fid], observations=staged))
                except (ValueError, TypeError) as exc:
                    issues.append(f'Invalid feature measurements: {exc}')
            eligible = recognized and not issues
            if eligible: observations.extend(staged)
            features.append(dict(id=fid, owner_definition_id=pid, kind=kind,
                                 status='adapted' if eligible else 'unresolved',
                                 routing_role='target_geometry' if eligible else None,
                                 manufacturing_process=None, issues=issues,
                                 source_collection=collection, source_reference=reference,
                                 source_record=deepcopy(feature)))
    # Preserve part bounds separately; never use AABB extents as shaft dimensions.
    context = {k: deepcopy(geometry.get(k)) for k in ('bounds_local_mm', 'net_volume_mm3',
               'surface_area_mm2', 'face_labels', 'feature_coverage', 'feature_candidates', 'issues',
               'valid', 'closed_solids', 'solid_count')}
    payload = dict(part_id=pid, feature_ids=[f['id'] for f in features], observations=observations)
    return dict(definition_id=pid, coordinate_frame='definition_local', features=features,
                geometry_context=context, requirements_input=payload,
                requirements=build_requirements(payload),
                coverage='not_assessed', source_reference=reference)


def adapt_matched_cad(cad: dict, matches: dict) -> dict:
    """Adapt linked definitions once; retain every matched instance and its placement."""
    if cad.get('schema_version') != 'stonair-universal-cad-interpretation-7':
        raise ValueError('Only Universal CAD Interpreter schema v7 is supported')
    if matches.get('schema_version') != 'stonair-cad-bom-matches-1':
        raise ValueError('Unsupported CAD/BOM matching schema')
    if cad.get('units', {}).get('length') != 'mm':
        raise ValueError('Interpreter coordinates and *_mm fields require millimetres')
    def registry(records):
        result = {_id(r['id']): r for r in records}
        if len(result) != len(records): raise ValueError('Duplicate CAD registry IDs')
        return result
    parts, instances = registry(cad['parts']), registry(cad['instances'])
    seen, links, unresolved = set(), [], []
    for match in matches['instances']:
        iid = match['instance_id']
        if iid in seen or iid not in instances: raise ValueError('Duplicate or unknown match instance')
        seen.add(iid)
        instance = instances[iid]
        if instance['part_id'] != match['definition_id'] or instance['part_id'] not in parts:
            raise ValueError('Match references the wrong CAD definition')
        if match['status'] != 'matched':
            unresolved.append(deepcopy(match)); continue
        _id(match['bom_row_id'])
        links.append(dict(match=deepcopy(match), placement_world=deepcopy(instance.get('placement_world'))))
    if seen != set(instances): raise ValueError('Match results do not cover every CAD instance')
    reference = _id(cad['source']['file'])
    if cad['source'].get('sha256'): reference += '#sha256:' + cad['source']['sha256']
    used = {link['match']['definition_id'] for link in links}
    return dict(schema_version=VERSION, definitions=[adapt_part(p, source_reference=reference)
                for p in cad['parts'] if p['id'] in used], instance_links=links,
                unresolved_matches=unresolved, unadapted_definition_ids=sorted(set(parts)-used),
                quantity_reconciliation=deepcopy(matches.get('quantity_reconciliation', [])))
