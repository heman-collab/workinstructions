"""Map declared BOM columns/cells to the shared physical-measurement engine.

No density, dimensions, units or quantity basis are guessed from part identity.
Raw fields remain intact. Missing/ambiguous units become explicit gaps.
"""
import math
import re
from decimal import Decimal
from fractions import Fraction

from app.core.measurements import normalize_measurement, calculate_measurements

ROLES = {
    'unit mass':('unit_mass','mass_per_item'), 'unit weight':('unit_mass','mass_per_item'),
    'mass per piece':('unit_mass','mass_per_item'), 'weight per piece':('unit_mass','mass_per_item'),
    'total mass':('mass','mass'), 'total weight':('mass','mass'),
    'mass':('mass','mass'), 'weight':('mass','mass'),
    'qty':('quantity',None), 'quantity':('quantity',None), 'count':('quantity',None),
    **{key:(key.replace(' ','_'),'length') for key in (
        'length','width','height','thickness','diameter','inner diameter','outer diameter',
        'turning diameter','turning length','bend length','wire diameter','thread diameter',
        'x travel','y travel','z travel')},
    **{key:(key.replace(' ','_'),key.replace(' ','_')) for key in (
        'area','volume','density','temperature','temperature difference','pressure','force',
        'torque','power','energy','voltage','current','duration','speed','acceleration',
        'mass flow','volume flow','amount of substance','luminous intensity')},
}
_NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'

def header_measurement(header):
    """Return semantic role and literal unit suffix, preserving SI prefix case."""
    # A declared count basis is not a physical-unit suffix.
    if _key(header) in {'qty assembly', 'quantity assembly', 'qty parent', 'quantity parent'}:
        return ('quantity', None, '')
    value = str(header).strip().replace('_',' ')
    for name in sorted(ROLES,key=len,reverse=True):
        m=re.match(r'^'+re.escape(name).replace(r'\ ',r'\s+')+r'(?=$|\s|[([])',value,re.I)
        if not m:continue
        suffix=value[m.end():].strip()
        if suffix.lower() in {'unit','units','uom','basis'}:return None
        if suffix.startswith(('(', '[')) and suffix.endswith((')',']')):suffix=suffix[1:-1].strip()
        return (*ROLES[name],suffix)
    return None

def _key(value):
    return re.sub(r'[^a-z0-9]+',' ',str(value).lower()).strip()

def scalar_cell(value):
    """Read one scalar and optional unit, including explicitly written fractions."""
    if isinstance(value,bool):raise ValueError('Boolean is not a physical value')
    if isinstance(value,(int,float,Decimal)):
        if not math.isfinite(float(value)):raise ValueError('Non-finite value')
        return float(value),''
    text=str(value).strip()
    if text.startswith('='):raise ValueError('Unevaluated formula')
    if ',' in text:raise ValueError('Ambiguous numeric separator; supply an ungrouped decimal')
    fraction=re.fullmatch(r'([+-]?)(?:(\d+)\s+)?(\d+)/(\d+)\s*(.*)',text)
    if fraction:
        sign,whole,numerator,denominator,unit=fraction.groups()
        amount=float(int(whole or 0)+Fraction(int(numerator),int(denominator)))
        return -amount if sign=='-' else amount,unit
    match=re.fullmatch(r'('+_NUMBER+r')\s*(.*)',text)
    if not match:raise ValueError('Expected one scalar and an optional unit, not a range or vector')
    return float(match[1]),match[2].strip()

def normalize_bom_measurements(raw, evidence):
    lookup={_key(k):v for k,v in raw.items() if v is not None and v!=''}
    observations={}; issues=[]; gaps=[]
    def issue(column,role,reason):
        issues.append({'column':str(column),'role':role,'reason':str(reason)})
        if role in {'mass','unit_mass','quantity'}:
            gaps.append('invalid_quantity_or_mass' if 'unit' not in str(reason).lower() else 'missing_or_unsupported_mass_unit' if role!='quantity' else 'invalid_quantity_unit')
        else:gaps.append('invalid_measurement:'+role)
    for column,value in raw.items():
        descriptor=header_measurement(column)
        if not descriptor or value is None or value=='':continue
        role,kind,header_unit=descriptor
        try:
            amount,cell_unit=scalar_cell(value)
            if amount<0 and kind not in {'temperature','temperature_difference'}:
                raise ValueError('Negative BOM amount is not permitted for this quantity')
            role_name=role.replace('_',' ')
            separate=lookup.get(role_name+' unit',lookup.get(role_name+' units',lookup.get(role_name+' uom','')))
            if not separate and role in {'mass','unit_mass'}:
                separate=lookup.get('mass unit','')
            if not separate and not header_unit and not cell_unit and role in {'mass','quantity'}:
                separate=lookup.get('unit',lookup.get('uom',''))
            unit=cell_unit or header_unit or str(separate).strip()
            unit_source='cell' if cell_unit else 'header' if header_unit else 'unit_column'
            if not unit and role=='quantity':unit='piece';unit_source='default_count_convention'
            if not unit:raise ValueError('Missing unit; dimensional value retained as unresolved')
            if re.search(r'\b(?:tons?|gallons?|gal)\b',unit,re.I):
                raise ValueError('Ambiguous unit; specify metric tonne, short_ton, long_ton, US or imperial volume')
            if unit in {'"','″'}:unit='inch'
            if unit in {"'",'′'}:unit='foot'
            declared_kind=kind
            if role=='quantity':
                # Explicit quantities can be a length/mass rather than an item count.
                declared_kind=None
            def convert(u):
                if role=='unit_mass':
                    # The field's name explicitly establishes a per-item basis.
                    base=normalize_measurement({'value':amount,'unit':u})
                    if base['dimensions']=={'mass':1.0}:u=f'({u})/piece'
                return normalize_measurement({'value':amount,'unit':u,'quantity_kind':declared_kind,
                    'role':role,'basis':'per_item' if role=='unit_mass' else 'as_stated',
                    'source':{'column':str(column),'reference':evidence,'raw_value':value,'unit_source':unit_source}})
            record=convert(unit)
            # Multiple unit declarations must denote the same scale/offset, not just the same dimension.
            for supplied in [header_unit,str(separate).strip()]:
                if supplied and supplied!=unit:
                    other=convert(supplied)
                    if record['dimensions']!=other['dimensions'] or not math.isclose(record['value'],other['value'],rel_tol=1e-9,abs_tol=1e-12):
                        raise ValueError('Conflicting unit declarations in header/cell/unit column')
            record['unit_source']=unit_source
            observations.setdefault(role,[]).append(record)
        except (ValueError,TypeError,ZeroDivisionError) as exc:
            issue(column,role,exc)
    normalized={}
    for role,records in observations.items():
        first=records[0]
        if any(r['dimensions']!=first['dimensions'] or not math.isclose(r['value'],first['value'],rel_tol=1e-9,abs_tol=1e-12) for r in records[1:]):
            issue('/'.join(r['original']['source']['column'] for r in records),role,'Conflicting measurements for the same field')
            if role in {'mass','unit_mass'}:gaps.append('conflicting_mass_fields')
        else:normalized[role]=first
    invalid_roles={i['role'] for i in issues}
    for role in invalid_roles:normalized.pop(role,None)
    count=normalized.get('quantity');per_item=normalized.get('unit_mass');mass=normalized.get('mass')
    if per_item:
        if not count or count['quantity_kind']!='count':
            gaps.append('unit_mass_requires_quantity');issue('unit_mass','unit_mass','Per-item mass requires a valid item count')
        else:
            derived=calculate_measurements(per_item['original'],count['original'],operation='multiply',target_unit='kg',result_kind='mass')
            derived['derivation']='Declared per-item mass × declared item count'
            if mass and not math.isclose(mass['value'],derived['value'],rel_tol=1e-9,abs_tol=1e-12):
                gaps.append('conflicting_mass_fields');issue('unit_mass','mass','Declared total mass conflicts with per-item mass × count')
            else:mass=mass or derived
    mass_unsafe=any(i['role'] in {'mass','unit_mass','quantity'} for i in issues)
    return {'normalized':normalized,'observations':observations,'issues':issues,
            'gaps':sorted(set(gaps)),
            'stated_mass_kg':str(Decimal(str(mass['value'])).normalize()) if mass and not mass_unsafe else None,
            'mass_derivation':mass if mass and mass.get('derivation') else None}
