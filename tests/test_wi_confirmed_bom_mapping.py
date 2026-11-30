import json
from types import SimpleNamespace as N
import pytest
from work_instruction.confirmed_bom_mapping import confirmed_name_mappings
from work_instruction.assembly_contracts import VersionedRecord


def request():
    return N(bom=N(source=N(content_sha256='a'*64), original_json=json.dumps({'rows': [{'evidence_reference': 'sha256:'+'a'*64+':row1',
        'raw_fields': {'CAD part ID': 'A'}}]}), rows=[N(source_row_id='row1', row_id='bom:row1',
        quantity=N(value=1, basis='per_assembly'))]), structure=N(structure=N(
            definitions=[N(definition_id='def1', source=N(display_name='A'))],
            occurrences=[N(definition_id='def1', occurrence_id='occ1')])))


def test_explicit_confirmation_retains_source_scopes():
    evidence = VersionedRecord(record_id='user', revision='1').as_reference()
    associations, quantities = confirmed_name_mappings(request(), evidence)
    assert associations[0].cad_id == 'occ1' and associations[0].bom_row_id == 'bom:row1'
    assert associations[0].evidence == quantities[0].evidence == (evidence,)
    assert quantities[0].occurrence_ids == ('occ1',)
    assert quantities[0].source_basis == 'per_assembly'


@pytest.mark.parametrize('change', ['duplicate', 'name', 'quantity'])
def test_confirmation_cannot_expand_to_ambiguous_or_changed_population(change):
    req = request()
    if change == 'duplicate':req.structure.structure.occurrences.append(N(definition_id='def1', occurrence_id='occ2'))
    if change == 'name':req.structure.structure.definitions[0].source.display_name = 'B'
    if change == 'quantity':req.bom.rows[0].quantity.value = 2
    with pytest.raises(ValueError):
        confirmed_name_mappings(req, VersionedRecord(record_id='user', revision='1').as_reference())
