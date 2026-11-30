"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

import re

from app.core.measurements import normalize_measurement

VERSION = 'stonair-spec-attribution-1'

_NUMBER = r'\d+(?:,\d{3})*(?:\.\d+)?'

_UNIT = (r'(?:kg|g|tonne|tonnes|t|pcs|pieces|items|m[²³23]?|mm|cm|L|l|litre|liter)\s*(?:/|per\s+)\s*'
         r'(?:hours?|hrs?|h|minutes?|mins?|min|seconds?|sec|s)'
         r'|(?:BTU|Btu)\s*/\s*(?:h|hr)|kVA|kW|MW|mW|W|watts?|kilowatts?|hp|horsepower|rpm|Hz|mm|cm|inches|inch|kg|g|ms|min|minutes?|seconds?|s|hours?|h|m')

_VALUE_UNIT = re.compile(rf'(?<![\w.,+\-])(?P<value>{_NUMBER})\s*(?P<unit>{_UNIT})(?![\w/])')

_UNIT_ONLY = re.compile(rf'(?<![\w])(?:{_UNIT})(?![\w/])')

_RANGE = re.compile(rf'{_NUMBER}\s*(?:-|–|—|to|±|\+/-)\s*{_NUMBER}')

_MODEL_TOKEN = re.compile(r'\b[A-Z]+(?:[A-Z0-9]*[-/]\d[\w/-]*|\d+[A-Z0-9/-]*)\b')

_ROLES = (
    ('workpiece_thickness', r'(?:sheet|workpiece|material|cutting)\s+thickness'),
    ('workpiece_length', r'(?:workpiece|working|cutting)\s+length'),
    ('workpiece_width', r'(?:workpiece|working|cutting)\s+width'),
    ('workpiece_height', r'(?:workpiece|working|cutting)\s+height'),
    ('workpiece_diameter', r'(?:workpiece|turning|cutting)\s+diameter'),
    ('workpiece_mass', r'(?:workpiece|payload)\s+(?:weight|mass)|maximum\s+payload'),
    ('electrical_input', r'electrical?\s+(?:input|power\s+input|power\s+consumption)|(?:electrical|electricity)\s+consumption|power\s+consumption|average\s+power\s+input\s+in\s+production|connected\s+(?:electrical\s+)?load'),
    ('mechanical_output', r'(?:motor|mechanical|shaft)\s+(?:power\s+)?output|shaft\s+power'),
    ('optical_output', r'(?:laser|optical)\s+(?:output\s+)?power|optical\s+output'),
    ('thermal_output', r'(?:thermal|heat)\s+(?:power\s+)?output'),
    ('electrical_output', r'electrical?\s+(?:power\s+)?output'),
    ('production_rate', r'throughput|production\s+(?:rate|capacity|speed)|output\s+rate|\byield\s*/'),
    ('feed_speed', r'feed\s*(?:rate|speed)|cutting\s+speed|line\s+speed'),
    ('rotational_speed', r'(?:spindle|motor|rotational)\s+speed|\brpm\b'),
    ('cycle_time', r'cycle\s+(?:time|duration)'),
    ('batch_capacity', r'batch\s+(?:load|size|capacity)|charging\s+capacity'),
    ('installed_power', r'installed\s+power|total\s+(?:installed\s+|electrical\s+|motor\s+)?power|machine\s+power'),
    # main drive (spindle / main motor) rating
    ('main_drive_rating', r'(?:spindle|main|principal)\s+(?:drive\s+)?motor(?:\s+(?:power|rating))?|spindle\s+(?:drive\s+)?power|main\s+(?:drive\s+)?power|motor\s+(?:rating|power)'),
    ('heating_power_unspecified', r'heating\s+power'),
)

# if a label matches several roles, whole-machine wins
_ROLE_PRIORITY = {frozenset({'installed_power','main_drive_rating'}):'installed_power'}

_SECTION_HEADERS = {'parameter','parameters','specification','specifications','spec','specs','item','items','value','values',
                    'technical data','technical parameters','technical specification','technical specifications'}

def _identity_pattern(model):
    # Separator variation is allowed, but suffixes/configurations are not dropped.
    tokens = re.findall(r'\w+', model, re.UNICODE)
    if not tokens:
        raise ValueError('Selected model must contain letters or digits')
    return re.compile(r'(?<![\w/-])' + r'[\s‐‑–—-]*'.join(map(re.escape, tokens)) + r'(?![\w/-])', re.I)

def model_identity_terms(model):
    """Retain full identity and an explicit trailing model code, never a family."""
    terms=[model]
    suffix=re.search(r'\b[A-Z]{1,8}[ -]+\d+(?:[/\-][A-Z0-9]+)*$',model)
    if suffix and suffix[0]!=model: terms.append(suffix[0])
    return terms

_UNIT_CANONICAL = {'kw':'kW','kva':'kVA','hp':'hp','mw':'MW'}
_UNIT_SPELLING = re.compile(r'(?P<lead>\d\s*)(?P<unit>kw|kva|hp|mw)(?![\w/])', re.I)

_TEXT_TABLE_CODE = re.compile(r'[A-Za-z0-9./-]*(?:[A-Za-z][A-Za-z0-9./-]*\d|\d[A-Za-z0-9./-]*[A-Za-z])[A-Za-z0-9./-]*')
_CELL = r'\d[\d.,]*[A-Za-z/%°²³]*'

def _text_table_row(count):
    return re.compile(rf'(?P<label>[A-Za-z][A-Za-z()/ -]{{0,40}}?)\s+(?P<values>(?:{_CELL}\s+){{{count-1}}}{_CELL})\s*$')

def equivalent_restatement(text, matches):
    """True for '30 kW (40 hp)' style restatements (within 3%)."""
    first, second = matches
    if text[first.end():second.start()].strip() != '(' or not text[second.end():].lstrip().startswith(')'):
        return False
    try:
        a, b = [normalize_measurement({'value':float(m['value'].replace(',','')),'unit':m['unit']}) for m in (first, second)]
    except ValueError:
        return False
    if a['si_base']['unit'] != b['si_base']['unit'] or not a['si_base']['value']:
        return False
    return abs(a['si_base']['value']-b['si_base']['value']) <= 0.03*abs(a['si_base']['value'])

def model_is_mentioned(text, model):
    return any(_identity_pattern(term).search(text) for term in model_identity_terms(model))

def _role(label, measurement):
    hits = [role for role, pattern in _ROLES if re.search(pattern, label, re.I)]
    if len(hits) > 1:
        preferred = _ROLE_PRIORITY.get(frozenset(hits))
        if not preferred:return None, 'Multiple specification roles in one value context'
        hits = [preferred]
    role = hits[0] if hits else None
    kind = measurement['quantity_kind']
    if kind in {'power', 'apparent_power'}:
        if role in {'electrical_input','mechanical_output','optical_output','thermal_output','electrical_output','installed_power',
                    'main_drive_rating','heating_power_unspecified'}:
            return ('apparent_input' if kind == 'apparent_power' and role == 'electrical_input' else role), None
        if re.search(r'\binput\s+power|\bpower\s+input', label, re.I):
            return 'input_power_unspecified', None
        if re.search(r'\boutput\s+power|\bpower\s+output', label, re.I):
            return 'output_power_unspecified', None
        return None, 'Power unit present, but input/output and power meaning are unspecified'
    if role == 'production_rate' and kind in {'mass_flow','count_rate','area_rate','volume_flow'}:
        return role, None
    if role == 'feed_speed' and kind == 'speed': return role, None
    if role == 'rotational_speed' and 'frequency' in measurement['possible_quantity_kinds']: return role, None
    if role == 'cycle_time' and kind == 'duration': return role, None
    if role == 'batch_capacity' and kind in {'mass','count','volume'}: return role, None
    if role in {'workpiece_thickness','workpiece_length','workpiece_width','workpiece_height','workpiece_diameter'} and kind == 'length': return role, None
    if role == 'workpiece_mass' and kind == 'mass': return role, None
    return None, 'Specification role and unit are missing or incompatible'

def attribute_specifications(*, selected_model: str, text: str = '', pages: list | None = None,
                             model_aliases: list[str] | None = None, source: dict | None = None) -> dict:
    """Attribute only explicitly anchored model values. Pages may include tables.

    Tables are rectangular lists of cells with a single header row; selected model
    can be a column header or an entry in the first (model) column. Merged headers
    are intentionally unresolved. Aliases must be supplied explicitly by caller.
    """
    if not isinstance(selected_model,str) or not selected_model.strip() or len(selected_model)>256:
        raise ValueError('Selected model must be nonempty and at most 256 characters')
    aliases = list(dict.fromkeys(model_identity_terms(selected_model) + (model_aliases or [])))
    if len(aliases)>10 or any(not isinstance(x,str) or not x.strip() or len(x)>256 for x in aliases):
        raise ValueError('At most eight nonempty model aliases of 256 characters are allowed')
    patterns = [_identity_pattern(x) for x in aliases]
    source = dict(source or {})
    observations, unresolved, intervals = [], [], []
    material_limits = []
    table_count = 0

    def match(value): return any(p.search(str(value)) for p in patterns)
    def exact(value): return any(p.fullmatch(str(value).strip()) for p in patterns)
    def gap(reason, quote, location):
        unresolved.append({'reason':reason,'quote':str(quote)[:2000],'location':location})

    def consume(label, value, location, method):
        quote = f'{label}: {value}' if label else str(value)
        if re.search(r'(?:≤|≥|<|>|\bup to\b|\bat least\b)',quote,re.I):
            gap('Bounded specification requires a bound/operating-condition model',quote,location);return
        if _RANGE.search(str(value)):
            # Preserve a model-bound throughput interval without pretending its
            # midpoint or upper endpoint is the part's actual production rate.
            bounds=re.fullmatch(rf'\s*({_NUMBER})\s*(?:-|–|—|to)\s*({_NUMBER})\s*({_UNIT})?\s*',str(value))
            units=list(dict.fromkeys(m[0] for m in _UNIT_ONLY.finditer(label)))
            if bounds and (bounds[3] or len(units)==1):
                try:
                    unit=bounds[3] or units[0]
                    low,high=[normalize_measurement({'value':float(v.replace(',','')),'unit':unit,
                              'subject_id':selected_model,'source':{**source,**location,'quote':quote}}) for v in (bounds[1],bounds[2])]
                    role,_=_role(label,low)
                    if role=='production_rate' and 0<low['value']<=high['value']:
                        intervals.append({'selected_model':selected_model,'role':role,'lower':low,'upper':high,
                            'quote':quote,'location':location,'attribution_method':method,
                            'attribution_status':'model_attributed_interval_requires_operating_assumption'})
                except ValueError: pass
            gap('Range/tolerance requires a configuration or interval model',quote,location); return
        if re.search(r'\b(?:not available|not applicable|not supported|not suitable|optional|option)\b',quote,re.I):
            gap('Unavailable or optional configuration; not a selected standard specification',quote,location); return
        # spec pages write kW as 11kw, 15KW, 22 Kw
        material = _UNIT_SPELLING.sub(lambda m:m['lead']+(m['unit'] if m['unit'][0]=='m' else _UNIT_CANONICAL[m['unit'].casefold()]),str(value))
        # A row may state "yield/h" while its value cell states "20 kg".
        # Bind the explicit denominator from that same column's header only.
        rate_header=re.search(r'\b(?:yield|throughput|output|capacity)\s*/\s*(h|min|s)\b',label,re.I)
        if rate_header and re.fullmatch(rf'{_NUMBER}\s*(?:kg|g|pcs|pieces|L|m[²³23])',material.strip()):
            material += '/'+rate_header[1].lower()
        if re.fullmatch(_NUMBER, material.strip()):
            units = list(dict.fromkeys(m[0] for m in _UNIT_ONLY.finditer(label)))
            if len(units)!=1:
                gap('Numeric cell lacks one unambiguous header unit',quote,location); return
            material += ' ' + units[0]
        matches = list(_VALUE_UNIT.finditer(material))
        # Split only an explicitly named work envelope, after model attribution
        # and the configuration/range guards above. Never treat machine size as
        # the usable workpiece envelope. Preserve the original compound quote.
        if re.search(r'\b(?:working|cutting)\s+(?:area|range\s+X\s*[x×]\s*Y)\b', label, re.I):
            pair = re.fullmatch(rf'\s*({_NUMBER})\s*(mm|cm|m|inch|inches)?\s*[xX×]\s*({_NUMBER})\s*(mm|cm|m|inch|inches)?\s*', material)
            header_units = list(dict.fromkeys(m[0] for m in _UNIT_ONLY.finditer(label)))
            if pair:
                unit1 = pair[2] or pair[4] or (header_units[0] if len(header_units)==1 else None)
                unit2 = pair[4] or pair[2] or (header_units[0] if len(header_units)==1 else None)
                if unit1 and unit2:
                    start = len(observations)
                    for axis, number, unit in [('length',pair[1],unit1),('width',pair[3],unit2)]:
                        consume(re.sub(r'\b(?:area|range\s+X\s*[x×]\s*Y)\b',axis,label,flags=re.I),f'{number} {unit}',location,method)
                    for observation in observations[start:]:
                        if re.search(r'\bworking\s+range\b',label,re.I):
                            observation['qualifiers']=sorted(set(observation['qualifiers']+['max']))
                        observation['quote'] = quote
                        observation['measurement']['original']['source']['quote'] = quote
                        observation['condition_text'] = label
                    return
        # '30 kW (40 hp)' is one value, not two
        if len(matches)==2 and equivalent_restatement(material,matches):
            material = material[:matches[0].end()]+material[material.index(')',matches[1].end())+1:]
            matches = matches[:1]
        if len(matches)!=1:
            gap('Expected exactly one value with a supported unit in this specification cell/clause',quote,location); return
        found = matches[0]
        # Footnotes/options after a cell value are not discarded as if validated.
        if method.startswith('table') and material[found.end():].strip():
            gap('Value cell contains additional conditions or footnotes',quote,location); return
        try:
            measurement = normalize_measurement({'value':float(found['value'].replace(',','')),
                'unit':found['unit'], 'subject_id':selected_model,
                'source':{**source,**location,'quote':quote}})
        except ValueError as exc:
            gap(str(exc),quote,location); return
        role, reason = _role(quote,measurement)
        if not role:
            gap(reason,quote,location); return
        measurement['original']['role'] = role
        qualifiers = sorted(set(re.findall(r'\b(?:rated|nominal|maximum|minimum|max|peak|average|idle|standby|continuous)\b',quote,re.I)))
        observations.append({'selected_model':selected_model,'role':role,'measurement':measurement,
            'qualifiers':[x.lower() for x in qualifiers], 'condition_text':label or str(value),
            'attribution_method':method,'location':location,'quote':quote,
            'attribution_status':'explicit_model_evidence','production_energy_ready':False})

    def table(rows, location, page_title=''):
        if not rows or len(rows)<2: return
        rows = [[str(c or '').strip() for c in row] for row in rows]
        # One explicit model spanning multiple power columns. Keep variants
        # separate: never select the largest capacity as an unqualified limit.
        if len(rows[0])==2 and exact(rows[0][1]):
            power_rows=[r for r in rows[1:] if re.fullmatch(r'Laser power\s*\(W\)',r[0],re.I)]
            if len(power_rows)==1 and len(power_rows[0])>2 and all(re.fullmatch(_NUMBER,v) for v in power_rows[0][1:]):
                powers=power_rows[0][1:]; in_thickness=False
                for ri,row in enumerate(rows[1:],2):
                    if re.search(r'Material thickness\s*\(max\.',row[0],re.I):
                        in_thickness=True;continue
                    material=re.fullmatch(r'-\s*([A-Za-z ]+)\s*\(mm\)',row[0])
                    if in_thickness and material and len(row)==len(powers)+1 and all(re.fullmatch(_NUMBER,v) for v in row[1:]):
                        for ci,(power,value) in enumerate(zip(powers,row[1:]),2):
                            material_limits.append({'model':selected_model,'material':material[1].strip(),
                                'value':float(value),'unit':'mm','laser_power_w':float(power),
                                'source':source,'location':{**location,'row':ri,'column':ci},
                                'quote':f'{selected_model}; Laser power {power} W; Material thickness (max.): {row[0]} {value}',
                                'conditions':'Published maximum; material quality, environment and installed configuration require verification'})
                    elif in_thickness and not material:in_thickness=False
        # skip section heading rows like 'Capacity'
        rows = [rows[0]]+[row for row in rows[1:] if not (len(row)<len(rows[0]) and sum(bool(c) for c in row)<=1)]
        # merged-cell rows can't be matched to columns, skip just that row
        misaligned = [row for row in rows[1:] if len(row)!=len(rows[0])]
        if misaligned and len(misaligned)<len(rows)-1:
            for row in misaligned:gap('Table row with merged cells skipped; cannot be aligned to model columns',str(row)[:500],location)
            rows = [row for row in rows if len(row)==len(rows[0])]
        if len(rows)<2: return
        widths = {len(row) for row in rows}
        if len(widths)!=1 or not rows[0]:
            gap('Nonrectangular table cannot be safely aligned',str(rows)[:1000],location); return
        header = rows[0]
        columns = [i for i,c in enumerate(header) if exact(c)]
        selected_rows = [i for i,row in enumerate(rows[1:],1) if exact(row[0])]
        if len(columns)>1 or (columns and selected_rows):
            gap('Ambiguous model table orientation or duplicate selected-model headers',str(header),location); return
        if columns:
            index = columns[0]
            if index == 0:
                gap('Selected-model column lacks a parameter-label column',str(header),location); return
            unit_columns = [i for i,c in enumerate(header) if c.lower() in {'unit','units'}]
            for r,row in enumerate(rows[1:],1):
                label = row[0]
                if len(unit_columns)==1: label += ' ('+row[unit_columns[0]]+')'
                consume(label,row[index],{**location,'row':r+1,'column':index+1},'table_model_column')
        elif selected_rows and header[0].lower() in {'model','machine model','type','model number','machine size','size','sizes'}:
            for r in selected_rows:
                for c in range(1,len(header)):
                    consume(header[c],rows[r][c],{**location,'row':r+1,'column':c+1},'table_model_row')
        else:
            # Some OEMs place model identities after an article-number column and
            # split labels over two physical rows. Combine only the SAME column;
            # do not fill merged/blank labels across neighbouring columns.
            positions=[(r,c) for r,row in enumerate(rows) for c,cell in enumerate(row) if exact(cell)]
            if len(positions)==1 and positions[0][0] in {1,2}:
                r,model_column=positions[0]
                labels=[' '.join(rows[h][c] for h in range(r) if rows[h][c]) for c in range(len(header))]
                identity_label=labels[model_column]
                if identity_label and not _VALUE_UNIT.search(identity_label):
                    for c,label in enumerate(labels):
                        if c!=model_column and label:
                            consume(label,rows[r][c],{**location,'row':r+1,'column':c+1,
                                'header_rows':list(range(1,r+1))},'table_model_row_multiline_header')
                    return
            # 'Parameter | Value' table on a page titled with this model only
            generic = len(header)==2 and header[0].casefold() in _SECTION_HEADERS and header[1].casefold() in _SECTION_HEADERS|{''}
            other_in_title = any(not match(m.group(0)) for m in _MODEL_TOKEN.finditer(page_title or ''))
            if generic and page_title and match(page_title) and not other_in_title and not any(_MODEL_TOKEN.search(c) and not match(c) for row in rows for c in row):
                for r,row in enumerate(rows[1:],1):
                    consume(row[0],row[1],{**location,'row':r+1,'column':2,'scope':'page title names the model'},'table_single_model_page')
                return
            if any(match(c) for row in rows for c in row):
                gap('Model mentioned in table but a single explicit model header/row was not found',str(rows)[:1000],location)

    if len(text)>250000 or (pages is not None and len(pages)>80):
        raise ValueError('Attribution accepts at most 250000 text characters or 80 pages')
    supplied = pages if pages is not None else [{'page':None,'text':text,'tables':[]}]
    if sum(len(str(p.get('text',''))) for p in supplied)>250000:
        raise ValueError('Combined page text exceeds 250000 characters')
    for page in supplied:
        page_number = page.get('page')
        for index, item in enumerate(page.get('tables',[])):
            table_count += 1
            if table_count>40:
                gap('Document table budget exceeded','',{'page':page_number}); break
            rows = item.get('rows',[])
            if len(rows)>200 or any(len(row)>40 for row in rows) or sum(len(str(c or '')) for row in rows for c in row)>50000:
                gap('Table exceeds size budget','',{'page':page_number,'table':index+1});continue
            title=next((l.strip() for l in str(page.get('text','')).splitlines() if l.strip()),'')[:300]
            table(rows,{'page':page_number,'table':index+1,'bbox':item.get('bbox')},title)
        scope = False; remaining = 0; text_table = None
        for line_number,line in enumerate(str(page.get('text','')).splitlines(),1):
            line=line.strip(); location={'page':page_number,'line':line_number,'locator_basis':'page narrative text' if pages is not None else 'supplied text'}
            if not line:
                scope=False;continue
            # PDF table as text: 'TYPE ST63W ST100W ...' then one value per model per row
            header=re.match(r'^(?:type|model|models|model\s*no\.?)\s*[:.]?\s+(.+)$',line,re.I)
            if header:
                codes=header[1].split()
                hits=[i for i,c in enumerate(codes) if exact(c)]
                if len(codes)>=2 and len(hits)==1 and all(_TEXT_TABLE_CODE.fullmatch(c) for c in codes):
                    text_table=[len(codes),hits[0],30];scope=False;continue
                text_table=None
            if text_table and text_table[2]>0:
                row=_text_table_row(text_table[0]).search(line)
                if row:
                    text_table[2]-=1
                    cells=row['values'].split()
                    if len({re.sub(r'[\d.,]','',c).casefold() for c in cells})==1:
                        label=' '.join(row['label'].split()[-4:])
                        consume(label,cells[text_table[1]],{**location,'column':text_table[1]+1,'table':'text rows under a model header'},'text_table_model_column')
                    else:gap('Text table row mixes units across model columns',line,location)
                    continue
            heading = re.sub(r'^model\s*:\s*','',line,flags=re.I)
            if exact(heading):
                scope=True;remaining=12;continue
            if re.match(r'^model\s*:',line,re.I) or (_MODEL_TOKEN.search(line) and not match(line)):
                scope=False
            if match(line):
                rest=line
                for pattern in patterns: rest=pattern.sub('',rest)
                if _MODEL_TOKEN.search(rest):
                    gap('Multiple models mentioned in one line',line,location);scope=False;continue
                for clause in line.split(';'):
                    # Only independently model-labelled clauses are accepted here.
                    if match(clause): consume('',clause,location,'inline_model')
            elif scope and remaining>0:
                if _VALUE_UNIT.search(line):
                    consume('',line,location,'explicit_model_section');remaining-=1
                else: scope=False  # No arbitrary heading/paragraph carry-over.
            elif _VALUE_UNIT.search(line):
                gap('No explicit selected-model scope for this value',line,location)

    # Do not silently pick between competing values for the same operating role.
    by_role = {}
    for obs in observations: by_role.setdefault(obs['role'],[]).append(obs)
    conflicts=[]
    for role,items in by_role.items():
        values={(o['measurement']['value'],o['measurement']['unit']) for o in items}
        if len(values)>1:
            conflicts.append({'role':role,'status':'multiple_values_require_condition_selection','observation_count':len(items)})
            for obs in items: obs['attribution_status']='model_attributed_condition_unresolved'
    return {'schema_version':VERSION,'selected_model':selected_model,'source':source,
        'identity_terms':aliases,
        'status':'attributed' if observations and not conflicts else 'partial' if observations else 'unresolved',
        'specifications':observations,'interval_specifications':intervals,'material_limits':material_limits,'unresolved':unresolved[:500], 'conflicts':conflicts,
        'coverage':{r:len(by_role.get(r,[])) for r in ('electrical_input','mechanical_output','optical_output','electrical_output','thermal_output','production_rate')},
        'policy':'Explicit model attribution only; no efficiency, runtime, configuration selection or production energy inferred'}
