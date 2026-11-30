from copy import deepcopy

import pytest

from routing_requirements import build_requirements


def observation(**changes):
    record = dict(observation_id='cad-size', owner_id='shaft', property='diameter',
                  quantity_kind='length', value=16, unit='mm', status='measured',
                  evidence=[{'source': 'cad', 'reference': 'shaft.step', 'locator': 'face:3'}])
    record.update(changes)
    return record


def run(*records, **changes):
    payload = dict(part_id='shaft', revision='A', observations=list(records))
    payload.update(changes)
    return build_requirements(payload)


def test_equivalent_units_reconcile_without_losing_evidence_or_mutating_input():
    records = [observation(), observation(observation_id='bom-size', value=1.6, unit='cm',
               status='declared', evidence=[{'source': 'bom', 'reference': 'bom.xlsx', 'locator': 'B2'}])]
    original = deepcopy(records)
    result = run(*records)
    req = result['requirements'][0]
    assert req['status'] == 'resolved'
    assert req['value'] == pytest.approx(16)
    assert req['unit'] == 'mm'
    assert req['observations'][1]['value'] == 1.6
    assert req['observations'][1]['evidence'][0]['locator'] == 'B2'
    assert records == original
    assert result['revision'] == 'A'


def test_conflict_has_no_winner_in_either_order():
    a, b = observation(), observation(observation_id='bom-size', value=18, status='declared')
    for records in [(a, b), (b, a)]:
        req = run(*records)['requirements'][0]
        assert req['status'] == 'conflict'
        assert req['value'] is None
        assert len(req['observations']) == 2
        assert len(req['conflicting_observation_pairs']) == 1


def test_unknown_and_inferred_are_not_promoted_to_measured_values():
    for record, expected in [
        (observation(value=None, status='unresolved', basis='dimension absent'), 'unresolved'),
        (observation(status='inferred', basis='description suggests nominal diameter'), 'provisional')]:
        req = run(record)['requirements'][0]
        assert req['status'] == expected
        assert req['value'] is None
        assert req['observations'][0]['basis']


def test_unknown_alongside_known_stays_visible():
    req = run(observation(), observation(observation_id='missing', value=None,
              status='unresolved', basis='BOM diameter absent'))['requirements'][0]
    assert req['status'] == 'unresolved'
    assert req['value'] is None
    assert req['observations'][0]['normalized_value'] == 16


def test_feature_diameters_are_not_collapsed_into_part_dimensions():
    result = run(observation(), observation(observation_id='h1', owner_id='hole-1', value=8),
                 observation(observation_id='h2', owner_id='hole-2', value=10),
                 feature_ids=['hole-1', 'hole-2'])
    assert {r['owner_id']: r['value'] for r in result['requirements']} == {
        'shaft': 16, 'hole-1': 8, 'hole-2': 10}


@pytest.mark.parametrize('changes', [
    {'unit': 'kg'}, {'unit': 'not_a_unit'}, {'unit': None},
    {'value': True}, {'value': float('nan')}, {'value': float('inf')},
    {'value': -1}, {'value': 0}, {'value': '16'}, {'value': None},
    {'status': 'inferred'}, {'status': 'unresolved', 'value': None},
    {'status': 'unresolved', 'value': 1, 'basis': 'unknown'},
    {'evidence': []}, {'evidence': [{'source': 'cad', 'reference': ' '}]},
    {'owner_id': 'other-part'}, {'unexpected': 3},
    {'quantity_kind': 'count', 'value': 1.5, 'unit': 'piece'},
    {'quantity_kind': 'text', 'value': 'Steel', 'unit': 'mm'},
    {'quantity_kind': 'text', 'value': ' ', 'unit': None},
])
def test_invalid_records_fail_loudly(changes):
    with pytest.raises(ValueError):
        run(observation(**changes))


def test_material_grade_conflict_not_hidden_by_family():
    a = observation(property='material', quantity_kind='text', value='Steel', unit=None, status='declared')
    b = dict(a, observation_id='grade', value='Steel AISI 304')
    assert run(a, b)['requirements'][0]['status'] == 'conflict'


def test_mass_conversion_count_and_zero_angle():
    result = run(observation(property='mass', quantity_kind='mass', value=500, unit='g'),
                 observation(observation_id='qty', property='quantity', quantity_kind='count', value=12, unit='piece'),
                 observation(observation_id='angle', property='orientation', quantity_kind='angle', value=0, unit='degree'))
    assert [r['value'] for r in result['requirements']] == [.5, 12, 0]


@pytest.mark.parametrize('changes', [{'feature_ids': ['h', 'h']}, {'feature_ids': ['shaft']},
                                     {'feature_ids': [' ']}, {'schema_version': 'future'}])
def test_invalid_contract_identity(changes):
    with pytest.raises(ValueError):
        run(observation(), **changes)


def test_duplicate_observation_ids_rejected():
    with pytest.raises(ValueError):
        run(observation(), observation())


def test_empty_contract_does_not_claim_complete():
    assert run()['completeness'] == 'not_assessed'
    assert run()['requirements'] == []


def test_different_quantity_kinds_conflict_even_with_unknown_values():
    req = run(observation(), observation(observation_id='wrong-kind', quantity_kind='mass',
               unit='kg', value=None, status='unresolved', basis='incorrect field mapping'))['requirements'][0]
    assert req['status'] == 'conflict'
    assert req['kind_conflict'] is True


def test_conversion_roundoff_is_not_manufacturing_tolerance():
    req = run(observation(), observation(observation_id='other', value=16.00001))['requirements'][0]
    assert req['status'] == 'conflict'
