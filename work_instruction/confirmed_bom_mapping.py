"""Transport an explicit user confirmation of CAD-name mappings and quantity scope."""
import json
from .cad_bom_matcher import ExplicitAssociation, QuantityScope


def confirmed_name_mappings(request, evidence):
    raw = json.loads(request.bom.original_json)['rows']
    prefix = 'sha256:'+request.bom.source.content_sha256+':'
    by_locator = {r['evidence_reference'][len(prefix):]: r for r in raw
        if r.get('evidence_reference', '').startswith(prefix)}
    definitions = {d.definition_id: d.source.display_name for d in request.structure.structure.definitions}
    occurrences = {}
    for occurrence in request.structure.structure.occurrences:
        occurrences.setdefault(definitions.get(occurrence.definition_id), []).append(occurrence.occurrence_id)
    associations, quantities, claimed = [], [], set()
    for row in request.bom.rows:
        name = by_locator[row.source_row_id]['raw_fields'].get('CAD part ID')
        population = occurrences.get(name, [])
        if not name or len(population) != 1 or population[0] in claimed:
            raise ValueError('Confirmed CAD name must identify exactly one unused occurrence: '+str(name))
        if row.quantity.value != 1 or row.quantity.basis != 'per_assembly':
            raise ValueError('Confirmation only covers quantity one per assembly')
        claimed.add(population[0])
        statement = 'User confirmed this BOM CAD part ID maps to the identically named STEP part; quantity one applies to this single assembly.'
        associations.append(ExplicitAssociation(record_id=evidence.record_id+':map:'+row.row_id,
            revision=evidence.revision, scope='instance', cad_id=population[0], bom_row_id=row.row_id,
            evidence=(evidence,), statement=statement))
        quantities.append(QuantityScope(record_id=evidence.record_id+':quantity:'+row.row_id,
            revision=evidence.revision, bom_row_id=row.row_id,
            occurrence_ids=tuple(o.occurrence_id for o in request.structure.structure.occurrences),
            source_basis='per_assembly', evidence=(evidence,), statement=statement))
    if len(claimed) != len(request.structure.structure.occurrences):
        raise ValueError('Confirmation does not cover the retained CAD population')
    return tuple(associations), tuple(quantities)
