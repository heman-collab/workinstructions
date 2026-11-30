"""Conditional, domain-independent measurement pattern extraction.

Uses the existing dimensional engine. Candidate extraction is not permission to
choose a nominal value, invent axis labels or override conflicting observations.
"""
import re
from app.core.measurements import normalize_measurement
from app.services.bom_measurements import header_measurement, ROLES

NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
SIGNAL = re.compile(r'\d\s*(?:±|\+/-|[×x]|(?:mm|cm|kg|inch|lb|kWh|kW|MPa|°C)\b)|\d\s+[A-Za-zµ°]',re.I)
MAX_TEXT = 8000

def pending_fields(raw, primary):
    failed={str(i['column']) for i in primary.get('issues',[])}
    result=[]
    for column,value in raw.items():
        if value is None or value=='':continue
        # Successful structured fields never run through the fallback.
        descriptor=header_measurement(column)
        if str(column) in failed or (descriptor and descriptor[0] not in primary['normalized']) or (not descriptor and SIGNAL.search(str(value))):
            result.append((str(column),str(value)))
    return result

def _convert(value, unit, kind, source):
    if re.search(r'\b(?:tons?|gallons?|gal)\b',unit,re.I):
        raise ValueError('Ambiguous unit definition')
    if unit in {'"','″'}:unit='inch'
    return normalize_measurement({'value':float(value),'unit':unit,'quantity_kind':kind,'source':source})

def extract_field(column, text, reference):
    descriptor=header_measurement(column)
    role,kind,header_unit=descriptor or (None,None,'')
    source={'column':column,'reference':reference,'raw_text':text}
    out=[]
    if len(text)>MAX_TEXT:
        return [],['Field exceeds 8000-character extraction budget; original remains preserved']
    if text.lstrip().startswith('='):
        return [],['Formula is not evaluated by the fallback']
    if re.search(r'\d,\d',text):
        return [],['Ambiguous numeric separator; decimal/grouping convention required']
    base_offset=len(text)-len(text.lstrip())
    text=text.strip()
    def add(pattern,span,**data):
        out.append({'pattern':pattern,'source':{**source,'span':[base_offset+x for x in span]},
                    'status':'extracted_candidate','review_required':True,**data})
    try:
        # Entire-field patterns prevent a range from being misread as one scalar.
        tolerance=re.fullmatch(r'('+NUMBER+r')\s*(?:±|\+/-)\s*('+NUMBER+r')\s*(.*)',text)
        interval=re.fullmatch(r'('+NUMBER+r')\s*(?:to|–|—|-)\s*('+NUMBER+r')\s*(.*)',text,re.I)
        if tolerance or interval:
            match=tolerance or interval;a,b=float(match[1]),float(match[2]);unit=match[3].strip() or header_unit
            if tolerance and b<0:raise ValueError('Tolerance cannot be negative')
            lo,hi=(a-b,a+b) if tolerance else (a,b)
            if hi<lo:raise ValueError('Reversed interval')
            low=_convert(lo,unit,kind,source);high=_convert(hi,unit,kind,source)
            if kind not in {'temperature','temperature_difference'} and lo<0:raise ValueError('Negative physical BOM bound')
            add('tolerance' if tolerance else 'range',(0,len(text)),role=role,lower=low,upper=high,
                nominal=_convert(a,unit,kind,source) if tolerance else None,
                interpretation='Bounds preserved; no midpoint or production setting selected')
            return out,[]
        vector=re.fullmatch(r'(?:(L\s*[x×]\s*W\s*[x×]\s*[HT])\s*[:=]?\s*)?('+NUMBER+r')\s*[x×]\s*('+NUMBER+r')(?:\s*[x×]\s*('+NUMBER+r'))?\s*(.*)',text,re.I)
        if vector:
            label=vector[1];values=[vector[2],vector[3]]+([vector[4]] if vector[4] else [])
            unit=vector[5].strip() or header_unit
            axes=['length','width','thickness' if label and label[-1].upper()=='T' else 'height'] if label else [f'dimension_{i+1}' for i in range(len(values))]
            measurements=[]
            for axis,v in zip(axes,values):
                if float(v)<0:raise ValueError('Negative dimension')
                measurements.append({'axis':axis,'measurement':_convert(v,unit,'length',source)})
            add('dimension_vector',(0,len(text)),components=measurements,axis_assignment='explicit' if label else 'unspecified',
                interpretation='No volume or mass derived; shape, voids and density are not known')
            return out,[]
        # Free-text scalar clauses. Compound units are preserved; multiple observations stay separate.
        for clause in re.finditer(r'[^;\n]+',text):
            content=clause[0].strip()
            semantic=re.match(r'^(.*?)\s*[:=]\s*(.*)$',content)
            local_role,local_kind=role,kind
            body=content
            if semantic:
                name=re.sub(r'[_\s]+',' ',semantic[1].strip().lower())
                if name in ROLES:local_role,local_kind=ROLES[name];body=semantic[2]
            # Do not pick one number out of an unhandled range, tolerance or vector.
            if re.search(r'±|\+/-|\d\s*[x×–—]|\d\s*-\s*\d|\d\s+to\s+\d',body,re.I):continue
            for match in re.finditer(r'(?<![\w.])('+NUMBER+r')\s*([A-Za-zµ°%][A-Za-z0-9µ°²³/*^(). _-]*|["″])',body):
                unit_text=match[2].strip();tokens=unit_text.split()
                # Try complete units, then trim prose words, never numeric ranges.
                for end in range(len(tokens),0,-1):
                    unit=' '.join(tokens[:end])
                    try:
                        measure=_convert(match[1],unit,local_kind,source)
                        if measure['value']<0 and measure['quantity_kind'] not in {'temperature','temperature_difference'}:continue
                        if not measure['dimensions'] and unit not in {'%','percent','radian','rad','degree','deg'}:continue
                        body_offset=text.find(body,clause.start())
                        add('text_scalar',(body_offset+match.start(),body_offset+match.start(2)+len(unit)),role=local_role,measurement=measure,
                            interpretation='Explicit unit-bearing text; application role may still need review')
                        break
                    except (ValueError,TypeError):continue
        return out,[] if out else ['No supported unambiguous measurement pattern; source retained']
    except (ValueError,TypeError) as exc:
        return [],[str(exc)]

def apply_measurement_fallback(raw, primary, reference):
    pending=pending_fields(raw,primary)
    if not pending:
        primary['fallback']={'invoked':False,'reason':'Primary extraction sufficient for detected fields','candidates':[]}
        return primary
    candidates=[];unresolved=[]
    for column,text in pending:
        found,notes=extract_field(column,text,reference);candidates.extend(found)
        if notes:unresolved.append({'column':column,'reasons':notes})
    primary['fallback']={'invoked':True,'version':'measurement-pattern-fallback-1',
        'attempted_columns':[c for c,_ in pending],'candidates':candidates,'unresolved':unresolved,
        'policy':'Primary values and gaps preserved. Candidate ranges, roles and axes require review before calculation.'}
    return primary
