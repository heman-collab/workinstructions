"""Domain-independent description intake; evidence extraction, not a route oracle.

No part-family assignment is required. Unknown descriptions and designations are
preserved. Rules identify explicit attributes; manufacturing remains downstream.
"""
import re
from app.core.measurements import normalize_measurement

VERSION = 'bom-description-1'
PATTERNS = {
    'material': r'\b(?:stainless steel|carbon steel|tool steel|steel|alumin(?:um|ium)|copper|brass|bronze|titanium|nickel|silicone|nylon|polyethylene|polypropylene|polycarbonate|PTFE|ABS|PA66|PDMS|LiFePO4|LiPF6|Al2O3|graphite|glass|ceramic|wood|rubber)\b',
    'stock_form': r'\b(?:sheet(?:[ -]metal)?|plate|foil|powder|liquid|tube|tubing|bar(?: stock)?|wire|pellet[s]?)\b',
    'supplied_state': r'\b(?:profiled blank|rectangular blank|raw stock|finished part|pre[ -]cut|cold[ -]rolled|hot[ -]rolled|extruded|cast|forged|molded|moulded)\b',
    'geometry': r'\b(?:through[ -]holes?|blind[ -]holes?|threaded|unthreaded|pockets?|recess(?:es)?|cylindrical|folded|bent|perforated)\b',
    'finish': r'\b(?:anodized|anodised|galvanized|galvanised|painted|polished|coated|uncoated)\b',
    'grade': r'\b(?:T6061|6061(?:-T\d+)?|3003(?:-H\d+)?|C\d{5}|SAC\d+|AISI\s*\d+|ASTM\s*[A-Z]\d+|EN\s*\d+(?:-\d+)?|ISO\s*\d+(?:-\d+)?)\b',
    'temper': r'\b(?:T\d{1,3}|H\d{1,3})\b',
}
NUMBER = r'(?:\d+(?:\.\d+)?|\.\d+)'
LENGTH_UNIT = r'(?:millimeters?|millimetres?|centimeters?|centimetres?|inches|inch|mm|cm|in\b|m\b|["″])'
ROLE = r'(?:thickness|thick|length|long|width|wide|height|high|diameter|dia)'
ROLE_MAP = {'thick':'thickness','long':'length','wide':'width','high':'height','dia':'diameter'}


def _negated(text, start):
    prefix = re.split(r'[;,.]|\bbut\b', text[:start], flags=re.I)[-1]
    return bool(re.search(r'\b(?:no|not|without)\s+(?:\w+\s+){0,2}$', prefix, re.I))


def parse_description(description='', material='', specification='', *, parent_description='', parent_id='', reference=''):
    """Return source-backed attributes and candidates without changing BOM facts.

    English technical text currently supported. Arbitrary names are retained;
    recognition is extensible and deliberately not claimed to be exhaustive.
    """
    inputs = {k: str(v or '') for k,v in {
        'description':description, 'material':material, 'specification':specification}.items()}
    result = {'version':VERSION, 'part_label':inputs['description'], 'inputs':inputs,
        'assembly_context':{'parent_id':str(parent_id or ''), 'parent_description':str(parent_description or ''),
                            'interpretation':'Declared context only; fit and hierarchy are not verified'},
        'attributes':[], 'measurements':[], 'issues':[], 'uninterpreted_fields':[],
        'assessment':{'method':'deterministic evidence rules', 'probability':None,
                      'calibrated':False, 'scope':'Description attributes, not manufacturing certainty'}}
    def evidence(field, text, match):
        return {'field':field,'reference':reference,'span':list(match.span()),'text':match[0]}
    for field,text in inputs.items():
        if not text: continue
        if len(text)>8000 or text.lstrip().startswith('='):
            result['issues'].append(f'{field}: over extraction budget or unevaluated formula')
            result['uninterpreted_fields'].append(field)
            continue
        before = len(result['attributes']) + len(result['measurements'])
        for kind,pattern in PATTERNS.items():
            for match in re.finditer(pattern,text,re.I):
                tentative = bool(re.search(r'\b(?:candidate|assumed|unverified|tentative)\b',text,re.I))
                result['attributes'].append({'kind':kind,'value':match[0],
                    'polarity':'negated' if _negated(text,match.start()) else 'positive',
                    'certainty':'source_tentative' if tentative else 'stated',
                    'evidence':evidence(field,text,match)})
        # Only explicit labelled scalar lengths are promoted as description dimensions.
        # Ranges, tolerances, fractions and vectors stay visible and require richer parsing.
        complex_numeric = bool(re.search(r'±|\+/-|\d\s*(?:/|[x×–—]|-\s*\d|to\s*\d)',text,re.I))
        if complex_numeric:
            result['issues'].append(f'{field}: compound dimensions retained; use measurement fallback candidates')
        else:
            patterns = [rf'(?P<role>{ROLE})\s*[:=]?\s*(?P<value>{NUMBER})\s*(?P<unit>{LENGTH_UNIT})',
                        rf'(?<![\w.\-/])(?P<value>{NUMBER})\s*(?P<unit>{LENGTH_UNIT})\s*(?P<role>{ROLE})\b']
            for pattern in patterns:
                for match in re.finditer(pattern,text,re.I):
                    if _negated(text,match.start()): continue
                    role = ROLE_MAP.get(match['role'].lower(),match['role'].lower())
                    unit = match['unit'].lower()
                    if unit in {'"','″'}: unit='inch'
                    try:
                        measurement=normalize_measurement({'value':float(match['value']),'unit':unit,
                            'quantity_kind':'length','source':{'reference':reference,'field':field}},'mm')
                        result['measurements'].append({'role':role,'measurement':measurement,
                            'evidence':evidence(field,text,match)})
                    except ValueError as exc: result['issues'].append(f'{field}: {exc}')
        for match in re.finditer(r'\bM(?P<diameter>\d+(?:\.\d+)?)(?:\s*[x×]\s*(?P<pitch>\d+(?:\.\d+)?))?\b',text):
            result['attributes'].append({'kind':'metric_thread_designation','value':match[0],
                'polarity':'negated' if _negated(text,match.start()) else 'positive',
                'certainty':'candidate', 'evidence':evidence(field,text,match),
                'nominal_diameter_mm':float(match['diameter']),
                'suffix_dimension_candidate_mm':float(match['pitch']) if match['pitch'] else None,
                'note':'Metric-thread candidate; x suffix may be pitch or fastener length. No pitch, internal/external thread or manufacturing method is confirmed'})
        if before == len(result['attributes']) + len(result['measurements']):
            result['uninterpreted_fields'].append(field)
    if re.search(r'\bT6061\b',' '.join(inputs.values()),re.I):
        result['issues'].append('T6061 is ambiguous: possible alloy 6061; do not infer T6 temper')
    materials={a['value'].casefold().replace('aluminium','aluminum') for a in result['attributes']
               if a['kind']=='material' and a['polarity']=='positive'}
    if len(materials)>1:
        result['issues'].append('Multiple material cues: preserve possible composition or conflict; do not choose a replacement material')
    result['dimension_constraints_mm']={}
    for role in {m['role'] for m in result['measurements']}:
        values={m['measurement']['value'] for m in result['measurements'] if m['role']==role}
        if len(values)==1: result['dimension_constraints_mm'][role+'_mm']=values.pop()
        else: result['issues'].append(f'Conflicting description dimensions: {role}')
    result['status']='partial' if result['attributes'] or result['measurements'] else 'unresolved'
    return result
