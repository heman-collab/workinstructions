"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


import math

import re

from app.core.measurements import normalize_measurement

from app.services.specification_attribution import model_is_mentioned, model_identity_terms, _identity_pattern, _MODEL_TOKEN

REQUIREMENTS = {
    'thickness_mm': ('workpiece_thickness', 'mm'),
    'length_mm': ('workpiece_length', 'mm'), 'width_mm': ('workpiece_width', 'mm'),
    'height_mm': ('workpiece_height', 'mm'), 'diameter_mm': ('workpiece_diameter', 'mm'),
    'workpiece_mass_kg': ('workpiece_mass', 'kg'),
    'throughput_kg_per_h': ('production_rate', 'kg/h'),
    'batch_mass_kg': ('batch_capacity', 'kg'),
}

def _contains(text, term):
    return bool(term and re.search(r'(?<!\w)' + re.escape(term.strip()) + r'(?!\w)', text, re.I))

def text_compatibility(model, term, lines, source):
    """Check page lines that name this model for a material or tooling term.

    "not suitable" -> contradicted, "compatible materials: ..." -> supported,
    anything else is just a mention and stays unresolved.
    """
    evidence = []
    # Flattened HTML can put an entire catalogue on one line. Evaluate actual
    # sentences instead, without inheriting a model from a neighbouring sentence.
    lines=[clause for line in lines for clause in
           (re.split(r'(?<=[.!?])\s+(?=[A-Z])',line) if len(line)>2000 else [line])]
    for line in lines:
        if model_is_mentioned(line, model) and _contains(line, term):
            rest = line
            for identity in model_identity_terms(model):
                rest = _identity_pattern(identity).sub('', rest)
            # Another model code in the same clause is ambiguous, including
            # configuration alternatives. Preserve an unresolved result.
            if _MODEL_TOKEN.search(rest):
                continue
            evidence.append({'quote': line[:2000], **source})
    clauses = [c for e in evidence for c in re.split(r'[;.,]|\bbut\b|\bwhile\b|\bwhereas\b', e['quote'], flags=re.I)]
    negative = any(_contains(c, term) and re.search(r'\b(?:not suitable|not supported|not compatible|cannot|unsuitable)\b', c, re.I)
                   for c in clauses)
    positive = any(re.search(r'\b(?:supported materials?|compatible materials?|supported tooling|compatible tooling)\s*:', e['quote'], re.I)
                   and not re.search(r'\b(?:optional|option|depending|if|except|not)\b', e['quote'], re.I) for e in evidence)
    return {'status': 'contradicted' if negative else 'supported' if positive else 'unresolved', 'evidence': evidence[:8],
            'reason': 'Explicit negative evidence requires review' if negative else
            'Explicit model-scoped compatibility statement; operating conditions still require review' if positive else
            'Model-scoped mention found; exact compatibility/conditions require review' if evidence else
            'Model-specific requirement/evidence missing'}

def assess_machine(request, machine, text):
    """Use model-attributed specifications only; never document-wide machine size.

    Capacity checks require an explicit maximum. Material/tooling text matches
    are evidence candidates, not compatibility approval. No interpolation across
    grades, tooling or configurations is allowed.
    """
    checks = []
    material = request.get('material', '').strip()
    source = {'url': machine['source_url'], 'document_sha256': machine['brochure']['document_sha256']}
    constraints = request.get('constraints', {})
    specs = machine.get('model_specifications', {}).get('specifications', [])
    for key, value in constraints.items():
        if key == 'tooling':
            continue  # Textual compatibility is evaluated below.
        row = {'requirement': key, 'requested': value, 'status': 'unresolved', 'evidence': []}
        if key in REQUIREMENTS:
            role, unit = REQUIREMENTS[key]
            try:
                if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) <= 0:
                    raise ValueError('positive finite requirement needed')
                suitable = [s for s in specs if s['role'] == role and s['attribution_status'] == 'explicit_model_evidence'
                            and set(s.get('qualifiers', [])) & {'max', 'maximum'}
                            and not re.search(r'\b(?:with|without|using|when|depending|if|option|optional|configuration)\b', s['quote'], re.I)]
                # Thickness is material dependent. An unspecified/different grade cannot pass.
                if key == 'thickness_mm':
                    suitable = [s for s in suitable if material and _contains(s['quote'], material)]
                values = []
                for s in suitable:
                    original = s['measurement']['original']
                    converted = normalize_measurement({'value': original['value'], 'unit': original['unit']}, unit)
                    values.append(float(converted['value']))
                    row['evidence'].append({'quote': s['quote'], 'location': s['location'], **source})
                if values and len(set(values)) == 1:
                    row.update(status='supported' if float(value) <= values[0] else 'contradicted',
                               capacity=values[0], unit=unit, margin=values[0]-float(value))
                else:
                    row['reason'] = 'No single model/configuration-specific maximum for this requirement and material'
            except (ValueError, TypeError, KeyError) as exc:
                row['reason'] = str(exc)
        else:
            row['reason'] = 'Requirement has no validated comparison rule; retained for review'
        checks.append(row)
    for key, term in [('material', material), ('tooling', str(constraints.get('tooling', '') or ''))]:
        checks.append({'requirement': key, 'requested': term or None,
                       **text_compatibility(machine['model'], term, text.splitlines(), source)})
    for category, keys in [('dimensions', {'thickness_mm','length_mm','width_mm','height_mm','diameter_mm'}),
                           ('capacity', {'workpiece_mass_kg','throughput_kg_per_h','batch_mass_kg'})]:
        if not keys.intersection(constraints):
            checks.append({'requirement': category, 'requested': None, 'status': 'unresolved', 'evidence': [],
                           'reason': 'No operation-specific requirement supplied; cannot size equipment from BOM mass alone'})
    passed = sum(c['status'] == 'supported' for c in checks)
    failed = sum(c['status'] == 'contradicted' for c in checks)
    return {'status': 'contradicted' if failed else 'partially_supported' if passed else 'unresolved',
            'checks': checks, 'supported_count': passed, 'contradicted_count': failed,
            'coverage_fraction': passed / len(checks) if checks else 0,
            'coverage_is_not_probability': True, 'engineering_approved': False,
            'gaps': ['Tolerances, material condition, tooling configuration and operating duty need explicit evidence; no data-curve extrapolation.']}
