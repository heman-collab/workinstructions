from copy import deepcopy
import pytest
from cad_bom_matcher import match_cad_bom


def fixture():
    rows = [dict(row_id='r1', part_number='P1', revision='A', name='Plate', quantity=2, reference='bom:row1')]
    cad = {'parts': [dict(id='d1', part_number='P1', revision='A', name='Plate')],
           'instances': [dict(id='i1', part_id='d1'), dict(id='i2', part_id='d1')]}
    return rows, cad


def test_exact_match_counts_occurrences_not_definitions_and_preserves_inputs():
    rows, cad = fixture()
    before = deepcopy((rows, cad))
    result = match_cad_bom(rows, cad)
    assert result['summary']['matched_instances'] == 2
    assert result['quantity_reconciliation'][0]['status'] == 'balanced'
    assert result['instances'][0]['revision_status'] == 'confirmed'
    assert (rows, cad) == before


def test_name_only_never_automatches_even_when_unique():
    rows, cad = fixture()
    del cad['parts'][0]['part_number']
    result = match_cad_bom(rows, cad)
    assert result['summary']['instance_status_counts'] == {'ambiguous': 2}
    assert result['summary']['matched_instances'] == 0
    assert result['instances'][0]['basis'] == 'name_suggestion'


def test_explicit_definition_mapping_and_evidence():
    rows, cad = fixture()
    del cad['parts'][0]['part_number']
    result = match_cad_bom(rows, cad, [dict(scope='definition', cad_id='d1', bom_row_id='r1', reference='approved mapping')])
    assert result['summary']['matched_instances'] == 2
    assert result['instances'][0]['mapping_references'] == ['approved mapping']


def test_duplicate_part_numbers_require_instance_mapping():
    rows, cad = fixture()
    rows[0]['quantity'] = 1
    rows.append(dict(rows[0], row_id='r2'))
    assert match_cad_bom(rows, cad)['summary']['instance_status_counts'] == {'ambiguous': 2}
    maps = [dict(scope='instance', cad_id=i, bom_row_id=r, reference='mapping') for i, r in [('i1','r1'),('i2','r2')]]
    assert match_cad_bom(rows, cad, maps)['summary']['quantity_status_counts'] == {'balanced': 2}


@pytest.mark.parametrize('explicit', [False, True])
def test_revision_conflict_cannot_be_overridden(explicit):
    rows, cad = fixture()
    cad['parts'][0]['revision'] = 'B'
    maps = [dict(scope='definition', cad_id='d1', bom_row_id='r1', reference='mapping')] if explicit else []
    assert match_cad_bom(rows, cad, maps)['summary']['instance_status_counts'] == {'conflict': 2}


def test_missing_revision_is_not_claimed_verified():
    rows, cad = fixture()
    del cad['parts'][0]['revision']
    result = match_cad_bom(rows, cad)
    assert result['instances'][0]['revision_status'] == 'not_verified'


def test_conflicting_instance_and_definition_identity():
    rows, cad = fixture()
    cad['instances'][0]['part_number'] = 'OTHER'
    assert match_cad_bom(rows, cad)['instances'][0]['status'] == 'conflict'


def test_conflicting_mapping_scopes():
    rows, cad = fixture()
    rows.append(dict(rows[0], row_id='r2'))
    maps = [dict(scope='definition', cad_id='d1', bom_row_id='r1', reference='map1'),
            dict(scope='instance', cad_id='i1', bom_row_id='r2', reference='map2')]
    assert match_cad_bom(rows, cad, maps)['instances'][0]['status'] == 'conflict'


@pytest.mark.parametrize('quantity,status', [(None,'unknown_quantity'),(1,'mismatch'),(3,'mismatch')])
def test_missing_over_and_under_quantities(quantity, status):
    rows, cad = fixture(); rows[0]['quantity'] = quantity
    assert match_cad_bom(rows, cad)['quantity_reconciliation'][0]['status'] == status


@pytest.mark.parametrize('quantity', [True, 1.5, '2', 0, -1])
def test_invalid_quantity(quantity):
    rows, cad = fixture(); rows[0]['quantity'] = quantity
    with pytest.raises(ValueError): match_cad_bom(rows, cad)


@pytest.mark.parametrize('duplicate', ['rows','parts','instances'])
def test_duplicate_ids_fail_instead_of_double_counting(duplicate):
    rows, cad = fixture()
    target = rows if duplicate == 'rows' else cad[duplicate]
    target.append(deepcopy(target[0]))
    with pytest.raises(ValueError): match_cad_bom(rows, cad)


def test_bad_definition_reference():
    rows, cad = fixture(); cad['instances'][0]['part_id'] = 'missing'
    with pytest.raises(ValueError): match_cad_bom(rows, cad)


def test_unknown_mapping_target_and_duplicate_mapping_rejected():
    rows, cad = fixture()
    m = dict(scope='instance', cad_id='i1', bom_row_id='r1', reference='mapping')
    for maps in [[dict(m, cad_id='absent')], [dict(m, bom_row_id='absent')], [m,m]]:
        with pytest.raises(ValueError): match_cad_bom(rows, cad, maps)


def test_empty_registry_and_unused_definitions():
    rows, cad = fixture(); cad['instances'] = []
    result = match_cad_bom(rows, cad)
    assert result['unused_definition_ids'] == ['d1']
    assert result['unmatched_bom_row_ids'] == ['r1']


def test_known_revisions_select_only_matching_revision():
    rows, cad = fixture(); rows.append(dict(rows[0], row_id='r2', revision='B'))
    assert {r['bom_row_id'] for r in match_cad_bom(rows, cad)['instances']} == {'r1'}


def test_unknown_revision_candidate_not_silently_discarded():
    rows, cad = fixture(); rows.append(dict(rows[0], row_id='r2', revision=None))
    assert match_cad_bom(rows, cad)['instances'][0]['status'] == 'ambiguous'
