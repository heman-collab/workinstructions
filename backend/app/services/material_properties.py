from __future__ import annotations

import json
from pathlib import Path
import re

DATA = Path(__file__).with_name('material_properties.json')
AGREEMENT = 0.01
TEMPERATURE_WINDOW = 50
CONDITION = (r'quench\w*\s+(?:and|&)\s+temper\w*|\bT\d{1,3}\b|\bH\d{2,3}\b|\bO\b(?=\s*temper)|(?<=\d-)O\b|'
             r'anneal\w*|normali[sz]\w*|harden\w*')


def load(path=DATA):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def part_material(requirements):
    keys = ('material', 'material_specification', 'material_condition', 'specification', 'grade')
    return ' '.join(str(requirements.get(k) or '') for k in keys)


def grade_of(record, text):
    return any(re.search(r'(?<![\w.])' + re.escape(d) + r'(?![\w])', text, re.I) for d in record['designations'])


def conditions_in(text):
    return [m.group(0).casefold() for m in re.finditer(CONDITION, text, re.I)]


def covers(record, stated):
    accepted = [c.casefold() for c in record['conditions']]
    return 'any' in accepted or any(c in accepted for c in stated)


def resolve(property_name, requirements, temperature_K=None, data=None):
    data = data or load()
    text = part_material(requirements)
    stated = conditions_in(text)
    grade = [r for r in data['records'] if r['property'] == property_name and grade_of(r, text)]
    if not grade:
        return {'property': property_name, 'status': 'not_available',
                'reason': 'No sourced value for this grade; values for other grades or alloy families are not transferred'}
    grades = {r['grade'] for r in grade}
    if len(grades) > 1:
        return {'property': property_name, 'status': 'grade_ambiguous', 'grades': sorted(grades),
                'reason': 'The part names more than one grade; values are not pooled across grades'}
    usable = [r for r in grade if covers(r, stated)] if stated else [r for r in grade if 'any' in [c.casefold() for c in r['conditions']]]
    if not usable:
        return {'property': property_name, 'status': 'condition_not_covered' if stated else 'condition_not_stated', 'stated_condition': stated,
                'reason': 'Sourced values cover other conditions: ' + ', '.join(sorted({c for r in grade for c in r['conditions']}))}
    notes = []
    if not stated:
        notes.append('Part condition not stated; records apply to ' + ', '.join(sorted({c for r in usable for c in r['conditions']})))
    if temperature_K is not None:
        near = [r for r in usable if r.get('temperature_K') is None or abs(r['temperature_K'] - temperature_K) <= TEMPERATURE_WINDOW]
        if not near:
            return {'property': property_name, 'status': 'temperature_not_covered',
                    'reason': f'Sourced values are for {sorted({r["temperature_K"] for r in usable})} K; operation at {temperature_K} K'}
        usable = near
    if any(r.get('temperature_K') is None for r in usable):
        notes.append('Reference temperature not stated by every source')
    values = [r['value'] for r in usable]
    spread = (max(values) - min(values)) / min(values)
    evidence = [{'record': r['id'], 'quote': r['quote'], 'quality': r['quality'], **r['source']} for r in usable]
    if spread > AGREEMENT:
        return {'property': property_name, 'status': 'conflicting_sources', 'values': sorted(values),
                'evidence': evidence, 'reason': f'Sources disagree by {spread:.1%}; withheld, not averaged'}
    estimated = [r['id'] for r in usable if r['quality'] == 'source_estimate']
    if estimated:
        notes.append('Source states this value is an estimate; uncertainty not quantified by the source')
    value = sum(values) / len(values) if len(values) > 1 else values[0]
    applicability = [r.get('applicability') for r in usable if r.get('applicability')]
    return {'property': property_name, 'status': 'resolved' if len(usable) == 1 else 'consistent_sources',
            'value': {'value': value, 'unit': usable[0]['unit'], 'origin': 'sourced',
                      'basis': ('Single source' if len(usable) == 1 else f'{len(usable)} sources within {AGREEMENT:.0%}; midpoint of {sorted(values)}')
                               + ' for grade ' + usable[0]['grade'],
                      'evidence': {'quote': evidence[0]['quote'], 'url': evidence[0]['url'], 'document_role': 'material_reference',
                                   'all_sources': evidence},
                      'applicability_conditions': applicability + [
                          'Grade ' + usable[0]['grade'] + ', conditions ' + ', '.join(sorted({c for r in usable for c in r['conditions']}))]
                                                  + notes},
            'evidence': evidence, 'notes': notes}


def material_parameters(requirements, names, temperature_K=None):
    data = load()
    report = {name: resolve(name, requirements, temperature_K, data) for name in names}
    return {n: r['value'] for n, r in report.items() if 'value' in r}, report
