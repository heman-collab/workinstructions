"""Geometry-independent enclosing solid blanks with explicit allowances.

No universal numerical allowance, material grade, machine setup or hollow-stock
profile is inferred. A geometric enclosure is not manufacturing feasibility.
"""
from copy import deepcopy
from math import pi, sqrt, isfinite, isclose
from typing import Literal
from pydantic import Field, StrictInt, model_validator
from routing_requirements import ContractModel, Evidence
from app.core.measurements import normalize_measurement


class Measure(ContractModel):
    value: float = Field(ge=0)
    unit: str

    @model_validator(mode='before')
    @classmethod
    def numeric(cls, data):
        if not isinstance(data, dict) or isinstance(data.get('value'), bool) or not isinstance(data.get('value'), (int, float)):
            raise ValueError('Measurement must contain a numeric value and explicit unit')
        return data


class AvailableBlank(ContractModel):
    id: str = Field(min_length=1)
    dimensions: dict[str, Measure]
    minus_tolerance: dict[str, Measure] = Field(default_factory=dict)


class SizingRequest(ContractModel):
    scenario_id: str = Field(min_length=1)
    form: Literal['box', 'round_bar']
    allowances: dict[str, Measure]
    workholding: dict[str, Measure] = Field(default_factory=dict)
    axis: Literal['x', 'y', 'z'] | None = None
    available_sizes: list[AvailableBlank] = Field(default_factory=list)
    material: str | None = None
    density: Measure | None = None
    quantity: StrictInt = Field(default=1, gt=0)
    kerf: Measure | None = None
    cut_count: StrictInt = Field(default=0, ge=0)
    basis: str = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)


def _measure(m, kind='length'):
    r = normalize_measurement(dict(value=m.value, unit=m.unit, quantity_kind=kind))
    return float(r['value']) * (1000 if kind=='length' else 1)


def calculate_stock_size(adapted_part, request):
    """Size one definition. Box axes are definition-local; round-bar axis is explicit
    unless a single solid cylinder is verified. No rotation/nesting optimization.
    """
    r = SizingRequest.model_validate(request)
    keys = {'x_minus','x_plus','y_minus','y_plus','z_minus','z_plus'} if r.form=='box' else {'radial','start','end'}
    dims_keys = {'x','y','z'} if r.form=='box' else {'diameter','length'}
    if set(r.allowances) != keys or set(r.workholding)-keys:
        raise ValueError('Supply every machining allowance explicitly; workholding uses the same keys')
    if r.form=='box' and r.axis is not None:
        raise ValueError('Box uses definition-local xyz axes; axis applies only to round bars')
    a = {k:_measure(v) for k,v in r.allowances.items()}
    w = {k:_measure(v) for k,v in r.workholding.items()}
    padding = {k:a[k]+w.get(k,0) for k in keys}
    kerf = _measure(r.kerf) if r.kerf else 0
    if kerf and not r.cut_count:
        raise ValueError('A nonzero kerf requires an explicit cut_count')
    if r.cut_count and r.kerf is None:
        raise ValueError('cut_count requires explicit kerf, including explicit zero')
    density = _measure(r.density,'density') if r.density else None
    if density is not None and density<=0: raise ValueError('Density must be positive')
    if len({s.id for s in r.available_sizes}) != len(r.available_sizes):
        raise ValueError('Duplicate available stock ID')
    catalog=[]
    for s in r.available_sizes:
        if set(s.dimensions)!=dims_keys or set(s.minus_tolerance)-dims_keys:
            raise ValueError('Available stock dimensions do not match requested stock form')
        d={k:_measure(v) for k,v in s.dimensions.items()}
        t={k:_measure(v) for k,v in s.minus_tolerance.items()}
        if any(d[k]<=0 or d[k]-t.get(k,0)<=0 for k in d):
            raise ValueError('Available stock must have positive guaranteed dimensions')
        catalog.append((s.id,d,{k:d[k]-t.get(k,0) for k in d}))
    report=dict(schema_version='stonair-stock-sizing-1',definition_id=adapted_part['definition_id'],
        status='unresolved',request=r.model_dump(mode='json'),source_reference=adapted_part['source_reference'],
        coordinate_frame='definition_local',machining_allowances_mm=a,workholding_allowances_mm=w,
        scenario=None,issues=[],manufacturing_feasibility='not_assessed',
        limitations=['Enclosing solid stock only; hollow/profile/cast stock requires separate evidence.',
                    'No allowance values, stock availability, tolerance, workholding or material suitability inferred.',
                    'No optimized orientation, assembly union, nesting, yield or supplier bar-length optimization.'])
    g=adapted_part.get('geometry_context',{})
    volume=g.get('net_volume_mm3')
    if (g.get('valid') is not True or g.get('closed_solids') is not True or
        not isinstance(volume,(float,int)) or isinstance(volume,bool) or not isfinite(volume) or volume<=0):
        report['issues'].append('Valid closed solid geometry and positive net volume are required; re-adapt older CAD artifacts if validation metadata is absent')
        return report
    b=g.get('bounds_local_mm') or {}
    lo,hi=b.get('min'),b.get('max')
    if not all(isinstance(v,list) and len(v)==3 and all(isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x) for x in v) for v in (lo,hi)):
        report['issues'].append('Finite definition-local bounds are required'); return report
    span=[hi[i]-lo[i] for i in range(3)]
    if any(x<=0 for x in span) or volume>span[0]*span[1]*span[2]*(1+1e-7):
        report['issues'].append('Invalid or inconsistent solid envelope'); return report
    origin=[(lo[i]+hi[i])/2 for i in range(3)]
    basis='conservative_axis_aligned_bounding_box'
    if r.form=='box':
        target=dict(zip('xyz',span))
        minimum={k:target[k]+padding[k+'_minus']+padding[k+'_plus'] for k in target}
        placement=dict(min_mm=[lo[i]-padding[k+'_minus'] for i,k in enumerate('xyz')])
        axis=None
    else:
        cylinders=[f for f in adapted_part.get('features',[]) if f.get('status')=='adapted' and f.get('kind')=='external_cylinder']
        tight=None
        # A single cylindrical wall plus two end faces and matching volume gives
        # a tighter verified envelope. Compound/holed/freeform shapes use bounds.
        if g.get('solid_count')==1 and len(g.get('face_labels') or [])==2 and len(cylinders)==1:
            f=cylinders[0]['source_record'];d=f.get('diameter_mm',0);length=f.get('axial_extent_mm',0)
            vec=f.get('axis_direction')
            if (d>0 and length>0 and isinstance(vec,list) and len(vec)==3
                and all(isinstance(x,(int,float)) and isfinite(x) for x in vec)
                and isclose(sum(x*x for x in vec),1,abs_tol=1e-9)
                and all(isclose(span[i],abs(vec[i])*length+d*sqrt(max(0,1-vec[i]**2)),rel_tol=1e-7,abs_tol=1e-5) for i in range(3))
                and isclose(volume,pi*d*d*length/4,rel_tol=1e-9)):
                alignment = r.axis is None or abs(abs(vec['xyz'.index(r.axis)])-1)<1e-9
                if alignment: tight=(d,length,vec)
        if tight:
            target=dict(diameter=tight[0],length=tight[1]);axis=tight[2];basis='verified_single_solid_cylinder'
        else:
            if r.axis is None:
                report['issues'].append('Round-bar sizing for general geometry requires an explicit local x/y/z axis');return report
            i='xyz'.index(r.axis);other=[span[j] for j in range(3) if j!=i]
            target=dict(diameter=sqrt(sum(x*x for x in other)),length=span[i])
            axis=[int(j==i) for j in range(3)];basis='round_bar_enclosing_bounding_box'
        minimum=dict(diameter=target['diameter']+2*padding['radial'],length=target['length']+padding['start']+padding['end'])
        placement=dict(target_envelope_center_mm=origin,axis_direction=axis,
                       start_offset_mm=padding['start'],end_offset_mm=padding['end'])
    def blank_volume(d):return d['x']*d['y']*d['z'] if r.form=='box' else pi*d['diameter']**2*d['length']/4
    eligible=[(name,d) for name,d,guaranteed in catalog if all(guaranteed[k]+1e-9>=minimum[k] for k in minimum)]
    selected_id=None
    if catalog and not eligible:
        report.update(status='no_available_size',minimum_dimensions_mm=minimum,target_envelope_mm=target,enclosure_basis=basis)
        report['issues'].append('No supplied stock size meets minimum dimensions after minus tolerances');return report
    if eligible:selected_id,selected=min(eligible,key=lambda item:(blank_volume(item[1]),item[0]))
    else:selected=minimum.copy()
    if r.form=='round_bar':
        placement['blank_center_mm']=[origin[i]+axis[i]*(selected['length']-target['length']-2*padding['start'])/2 for i in range(3)]
        placement['extra_catalog_length_at_end_mm']=selected['length']-minimum['length']
    bv=blank_volume(selected)
    area=(selected['x']*selected['y'] if r.form=='box' else pi*selected['diameter']**2/4)
    # Box cuts are along local z; round bar cuts are along its declared axis.
    kv=area*kerf*r.cut_count
    total=bv*r.quantity+kv
    if not all(isfinite(x) for x in (bv,kv,total,*minimum.values(),*selected.values())):
        raise ValueError('Stock sizing exceeded finite numeric range')
    mass=None if density is None else dict(density_kg_m3=density,finished_part_kg=volume*density*1e-9,
        blank_per_part_kg=bv*density*1e-9,nominal_removal_per_part_kg=max(0,bv-volume)*density*1e-9,
        total_blanks_kg=bv*r.quantity*density*1e-9,kerf_loss_kg=kv*density*1e-9,
        total_material_kg=total*density*1e-9,status='conditional_on_declared_density_and_stock')
    if mass and any(not isfinite(v) for v in mass.values() if isinstance(v,(float,int))):
        raise ValueError('Mass calculation exceeded finite numeric range')
    scenario=dict(scenario_id=r.scenario_id,status='proposed',form='billet' if r.form=='box' else 'bar',
        make_buy='make',material=r.material,cross_section='rectangular' if r.form=='box' else 'round',
        basis=r.basis+'; calculated geometric stock proposal, requires engineering confirmation',
        evidence=[e.model_dump(mode='json') for e in r.evidence])
    names={'x':'width','y':'height','z':'length'} if r.form=='box' else {'diameter':'diameter','length':'length'}
    for key,name in names.items():scenario[name]=dict(value=selected[key],unit='mm')
    report.update(status='proposed',enclosure_basis=basis,target_envelope_mm=target,
        minimum_dimensions_mm=minimum,selected_dimensions_mm=selected,selected_stock_id=selected_id,
        stock_size_basis='supplied_catalog_minimum_nominal_volume' if catalog else 'calculated_minimum_not_verified_available',
        placement=placement,net_volume_mm3=volume,blank_volume_mm3=bv,kerf_volume_mm3=kv,
        total_material_volume_mm3=total,mass=mass,scenario=scenario)
    report['stock_tolerance_basis']='Declared minus tolerances applied; omitted tolerances remain unverified (nominal dimensions used)'
    return report


def main():
    """Run a shared explicit allowance policy separately for each CAD definition."""
    import argparse
    import json
    from pathlib import Path
    from cad_feature_adapter import adapt_part
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cad',type=Path,required=True,help='Universal CAD Interpreter v7 JSON')
    parser.add_argument('--request',type=Path,required=True,help='Explicit stock-sizing policy JSON')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.resolve() in (args.cad.resolve(),args.request.resolve()):
        parser.error('Output must differ from inputs')
    cad=json.loads(args.cad.read_text(encoding='utf-8-sig'))
    if cad.get('schema_version')!='stonair-universal-cad-interpretation-7':
        parser.error('Expected Universal CAD Interpreter v7 JSON')
    request=json.loads(args.request.read_text(encoding='utf-8-sig'))
    results=[calculate_stock_size(adapt_part(p,source_reference=str(args.cad)),request) for p in cad['parts']]
    payload=dict(schema_version='stonair-stock-sizing-batch-1',definitions=results,
        quantity_basis='Request quantity per definition; assembly instance counts are not automatically multiplied')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(payload,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(dict(output=str(args.output),definitions=len(results),statuses=[r['status'] for r in results])))


if __name__=='__main__':main()
