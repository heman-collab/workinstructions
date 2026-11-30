"""Conservative identity matching. Names suggest; explicit IDs establish links.

This module consumes normalized BOM rows and the interpreter's parts/instances
registry. It does not infer a part number from a CAD name or sum hierarchy nodes.
Quantities must be total piece counts for the supplied CAD scope, not quantities
per parent assembly. See docs/CAD_BOM_MATCHER.md for the input contract.
"""
from collections import Counter
from typing import Literal

from pydantic import Field, StrictInt, model_validator
from routing_requirements import ContractModel

VERSION = 'stonair-cad-bom-matches-1'


class BomRow(ContractModel):
    row_id: str = Field(min_length=1)
    part_number: str = Field(min_length=1)
    revision: str | None = Field(default=None, min_length=1)
    name: str | None = None
    quantity: StrictInt | None = Field(default=None, gt=0)
    reference: str = Field(min_length=1)


class Mapping(ContractModel):
    scope: Literal['instance', 'definition']
    cad_id: str = Field(min_length=1)
    bom_row_id: str = Field(min_length=1)
    reference: str = Field(min_length=1)


class CadIdentity(ContractModel):
    id: str = Field(min_length=1)
    part_id: str | None = None
    name: str | None = None
    part_number: str | None = Field(default=None, min_length=1)
    revision: str | None = Field(default=None, min_length=1)


def _unique(records, label):
    ids = [r.id if hasattr(r, 'id') else r.row_id for r in records]
    if len(set(ids)) != len(ids):
        raise ValueError(f'Duplicate {label} IDs would double-count or overwrite identities')


def match_cad_bom(bom_rows: list[dict], cad: dict, mappings: list[dict] | None = None) -> dict:
    """Return one outcome per CAD instance and quantity checks per BOM row.

    Explicit mappings take priority over ID search but cannot override known
    part-number or revision contradictions. Conflicting instance/definition maps
    are reported, never silently resolved. Missing revision is retained as a gap.
    """
    rows = [BomRow.model_validate(r) for r in bom_rows]
    def identity(record):
        return CadIdentity.model_validate({k: record[k] for k in CadIdentity.model_fields if k in record})
    definitions = [identity(p) for p in cad['parts']]
    instances = [identity(i) for i in cad['instances']]
    _unique(rows, 'BOM row'); _unique(definitions, 'CAD definition'); _unique(instances, 'CAD instance')
    by_row = {r.row_id: r for r in rows}
    by_def = {d.id: d for d in definitions}
    by_instance = {i.id: i for i in instances}
    if any(i.part_id not in by_def for i in instances):
        raise ValueError('CAD instance references an unknown definition')
    map_index = {}
    for raw in mappings or []:
        m = Mapping.model_validate(raw)
        registry = by_instance if m.scope == 'instance' else by_def
        if m.cad_id not in registry or m.bom_row_id not in by_row:
            raise ValueError('Mapping references an unknown CAD ID or BOM row')
        key = (m.scope, m.cad_id)
        if key in map_index:
            raise ValueError('Duplicate mapping targets must be resolved explicitly')
        map_index[key] = m
    results = []
    for instance in instances:
        definition = by_def[instance.part_id]
        numbers = {x.part_number for x in (instance, definition) if x.part_number is not None}
        revisions = {x.revision for x in (instance, definition) if x.revision is not None}
        explicit = [map_index[k] for k in [('instance', instance.id), ('definition', definition.id)] if k in map_index]
        record = {'instance_id': instance.id, 'definition_id': definition.id,
                  'status': 'unmatched', 'bom_row_id': None, 'candidate_row_ids': [],
                  'basis': None, 'issues': [], 'mapping_references': [m.reference for m in explicit]}
        if len(numbers) > 1 or len(revisions) > 1:
            record.update(status='conflict', issues=['CAD instance and definition identities disagree'])
        elif len({m.bom_row_id for m in explicit}) > 1:
            record.update(status='conflict', issues=['Instance and definition mappings disagree'])
        else:
            number = next(iter(numbers), None)
            revision = next(iter(revisions), None)
            candidates = [by_row[explicit[0].bom_row_id]] if explicit else [r for r in rows if number and r.part_number == number]
            if explicit:
                record['basis'] = 'explicit_mapping'
                r = candidates[0]
                if (number and r.part_number != number) or (revision and r.revision and revision != r.revision):
                    record.update(status='conflict', issues=['Explicit mapping contradicts known part number or revision'])
                    candidates = []
            else:
                record['basis'] = 'exact_part_number' if number else None
                if revision:
                    compatible = [r for r in candidates if r.revision is None or r.revision == revision]
                    if candidates and not compatible:
                        record.update(status='conflict', issues=['No BOM revision agrees with CAD revision'])
                    candidates = compatible
            record['candidate_row_ids'] = [r.row_id for r in candidates]
            if record['status'] != 'conflict':
                if len(candidates) == 1:
                    r = candidates[0]
                    record.update(status='matched', bom_row_id=r.row_id, bom_reference=r.reference)
                    record['revision_status'] = 'confirmed' if revision and r.revision else 'not_verified'
                    if record['revision_status'] == 'not_verified':
                        record['issues'].append('Revision missing on CAD or BOM; revision agreement is unverified')
                elif len(candidates) > 1:
                    record.update(status='ambiguous', issues=['Multiple BOM rows share this identity; explicit mapping required'])
                else:
                    # Names may propose candidates, never establish a match.
                    names = {x.name.strip().casefold() for x in (instance, definition) if x.name and x.name.strip()}
                    suggestions = [r.row_id for r in rows if r.name and r.name.strip().casefold() in names]
                    if suggestions:
                        record.update(status='ambiguous', candidate_row_ids=suggestions,
                                      basis='name_suggestion', issues=['Name agreement requires an explicit mapping'])
        results.append(record)
    counts = Counter(r['bom_row_id'] for r in results if r['status'] == 'matched')
    reconciliation = []
    for row in rows:
        count = counts[row.row_id]
        reconciliation.append({'bom_row_id': row.row_id, 'part_number': row.part_number,
                               'revision': row.revision, 'expected_instances': row.quantity,
                               'matched_instances': count,
                               'status': 'unknown_quantity' if row.quantity is None else 'balanced' if row.quantity == count else 'mismatch',
                               'difference': None if row.quantity is None else count - row.quantity})
    return {'schema_version': VERSION, 'instances': results, 'quantity_reconciliation': reconciliation,
            'unmatched_bom_row_ids': [r.row_id for r in rows if not counts[r.row_id]],
            'unused_definition_ids': sorted(set(by_def) - {i.part_id for i in instances}),
            'summary': {'cad_instances': len(instances), 'bom_rows': len(rows),
                        'matched_instances': sum(counts.values()),
                        'instance_status_counts': dict(Counter(r['status'] for r in results)),
                        'quantity_status_counts': dict(Counter(r['status'] for r in reconciliation))}}
