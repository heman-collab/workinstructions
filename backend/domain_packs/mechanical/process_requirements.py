"""Flat legacy constraints and optional feature-owned routing constraints.

The flat entry point retains its original behavior. Structured validation is
explicit and does not wire CAD into the existing process workflow.
"""
from math import isfinite

NUMERIC_FIELDS = {"length_mm", "width_mm", "height_mm", "thickness_mm",
                  "turning_diameter_mm", "turning_length_mm", "bend_length_mm",
                  "wire_diameter_mm", "thread_diameter_mm",
                  "x_travel_mm", "y_travel_mm", "z_travel_mm"}

def validate_constraints(values):
    c = dict(values or {})
    if c.keys() - NUMERIC_FIELDS - {"material", "strength_grade"}:
        raise ValueError("Unknown dimensional/material constraint")
    for k, v in c.items():
        if k in NUMERIC_FIELDS:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) or v <= 0:
                raise ValueError(f"{k} must be a positive finite number")
        elif not isinstance(v, str) or not v.strip():
            raise ValueError(f"{k} must be nonempty text")
    return c


FEATURE_CONSTRAINT_VERSION = 'stonair-feature-constraints-1'
_LENGTH_PROPERTIES = {
    'diameter', 'radius', 'depth', 'width', 'length', 'height', 'thickness',
    'cylindrical_length', 'axial_length', 'axial_extent', 'axial_depth',
    'cross_section_width', 'cross_section_height', 'across_flats', 'across_corners',
    'inner_diameter', 'outer_diameter', 'outer_across_flats', 'extrusion_length',
    'face_width', 'diameter_start', 'diameter_end',
}
_TEXT_PROPERTIES = {'material', 'strength_grade', 'material_grade', 'material_condition'}


def _constraint_kind(prop):
    """Whitelist physical meanings, including adapter profile/index paths."""
    import re

    if prop in _TEXT_PROPERTIES:
        return 'text'
    if prop in NUMERIC_FIELDS or prop in _LENGTH_PROPERTIES or (
        prop.endswith('_mm') and prop[:-3] in _LENGTH_PROPERTIES
    ):
        return 'length'
    if prop in {'mass', 'mass_kg'}:
        return 'mass'
    if prop in {'quantity', 'count'}:
        return 'count'
    if prop == 'surface_area_mm2':
        return 'area'
    if prop == 'net_volume_mm3':
        return 'volume'
    if prop == 'density':
        return 'density'
    if prop in {'included_angle_degrees', 'angle'}:
        return 'angle'
    if re.fullmatch(r'(diameters_mm|section_leg_extents_mm|section_leg_thicknesses_mm)\[(0|[1-9][0-9]*)\]', prop):
        return 'length'
    match = re.fullmatch(r'(segments|entrance_features)\[(0|[1-9][0-9]*)\]\.([a-z_]+)', prop)
    if match:
        field = match[3]
        if field.endswith('_mm') and field[:-3] in _LENGTH_PROPERTIES:
            return 'length'
        if field == 'included_angle_degrees':
            return 'angle'
    raise ValueError(f'Unsupported feature constraint property: {prop}')


def validate_feature_constraints(requirements, *, part_constraints=None,
                                 part_constraints_reference=None):
    """Validate step 01/03 requirements_input, preserving each feature owner.

    Optional legacy flat constraints become part-owned declared observations.
    They never overwrite feature dimensions or unresolved CAD/BOM evidence.
    Pass original observations, not precomputed/resolved output. Reconciliation
    is recomputed and all evidence/statuses are retained. No material inheritance,
    alias equivalence, tolerance resolution or process selection is performed.
    """
    from copy import deepcopy
    from routing_requirements import PartRequirements, build_requirements

    validated = PartRequirements.model_validate(requirements)
    payload = validated.model_dump(mode='json')
    if part_constraints is not None:
        flat = validate_constraints(part_constraints)
        if flat:
            if not isinstance(part_constraints_reference, str) or not part_constraints_reference.strip():
                raise ValueError('Legacy part constraints require a source reference')
            ids = {o['observation_id'] for o in payload['observations']}
            for field, value in flat.items():
                oid = f'legacy-part-constraint:{field}'
                while oid in ids:
                    oid += ':additional'
                ids.add(oid)
                payload['observations'].append(dict(
                    observation_id=oid, owner_id=payload['part_id'], property=field,
                    quantity_kind='length' if field in NUMERIC_FIELDS else 'text',
                    value=value, unit='mm' if field in NUMERIC_FIELDS else None,
                    status='declared', evidence=[dict(source='engineering',
                        reference=part_constraints_reference.strip(), locator=field)]))
    for obs in payload['observations']:
        expected = _constraint_kind(obs['property'])
        if obs['quantity_kind'] != expected:
            raise ValueError(f"{obs['property']} requires quantity_kind={expected}, not {obs['quantity_kind']}")
    reconciled = build_requirements(payload)
    part_values = {}
    feature_values = {fid: {} for fid in reconciled['feature_ids']}
    for record in reconciled['requirements']:
        owner = record['owner_id']
        dest = part_values if owner == reconciled['part_id'] else feature_values[owner]
        dest[record['property']] = deepcopy(record)
    return dict(schema_version=FEATURE_CONSTRAINT_VERSION,
                part_id=reconciled['part_id'], revision=reconciled['revision'],
                part_constraints=part_values, feature_constraints=feature_values,
                completeness='not_assessed',
                issues=[dict(owner_id=r['owner_id'], property=r['property'], status=r['status'])
                        for r in reconciled['requirements'] if r['status'] != 'resolved'],
                empty_feature_ids=[fid for fid, values in feature_values.items() if not values])
