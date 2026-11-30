"""Operation-category project manufacturing cost estimates from declared inputs.

Geometry is not a price or cycle-time source. Unknown costs stay unknown. One
currency and one selected route per part; no tax, profit or exchange conversion.
"""
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from pathlib import Path
import json
from pydantic import Field, StrictInt, model_validator
from routing_requirements import ContractModel


class CostInput(ContractModel):
    value: Decimal = Field(ge=0)
    reference: str = Field(min_length=1)
    basis: Literal['quoted','measured','assumed']

    @model_validator(mode='before')
    @classmethod
    def numeric(cls,data):
        if not isinstance(data,dict) or isinstance(data.get('value'),bool):
            raise ValueError('Cost input requires a nonnegative number, reference and basis')
        return data


class OperationCost(ContractModel):
    operation_id: str = Field(min_length=1)
    batch_size: StrictInt = Field(gt=0)
    machine_rate_per_hour: CostInput | None = None
    machine_hours_per_piece: CostInput | None = None
    setup_hours_per_batch: CostInput | None = None
    machine_rate_includes: list[Literal['labor','energy','tooling']] = Field(default_factory=list)
    labor_rate_per_hour: CostInput | None = None
    labor_hours_per_piece: CostInput | None = None
    setup_labor_hours_per_batch: CostInput | None = None
    energy_rate_per_kwh: CostInput | None = None
    energy_kwh_per_piece: CostInput | None = None
    setup_energy_kwh_per_batch: CostInput | None = None
    tooling_cost_per_batch: CostInput | None = None
    consumables_cost_per_piece: CostInput | None = None
    subcontract_cost_per_piece: CostInput | None = None


class PartCost(ContractModel):
    quantity: StrictInt | None = Field(default=None,gt=0)
    total_material_kg: CostInput | None = None
    material_rate_per_kg: CostInput | None = None
    operations: list[OperationCost] = Field(default_factory=list)


class CostRequest(ContractModel):
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    currency_decimals: StrictInt = Field(default=2,ge=0,le=4)
    parts: dict[str,PartCost]
    project_fixed_cost: CostInput | None = None
    overhead_percent: CostInput | None = None
    contingency_percent: CostInput | None = None


def estimate_project(reconstructed, request, *, routes=None):
    """Cost selected source operations. Explicit operation budgets are on a per
    finished-piece basis; users must include applicable yield/rework in budgets.
    """
    from run_workflow import select_routes
    r=CostRequest.model_validate(request)
    components=reconstructed['components']
    known={c['component_id'] for c in components}
    if not components or len(known)!=len(components):
        raise ValueError('Project requires nonempty, unique component identities')
    if set(r.parts)-known:raise ValueError('Cost request references unknown BOM parts')
    selected,selection_basis=select_routes(components,routes)
    missing=[];part_results=[];direct=Decimal(0);assumed=[]
    quantum=Decimal(1).scaleb(-r.currency_decimals)
    def money(v):return str(v.quantize(quantum,rounding=ROUND_HALF_UP))
    def val(value,path):
        if value is None:
            missing.append(path);return None
        if value.basis=='assumed':assumed.append(path)
        return value.value
    def product(*values):
        return None if any(v is None for v in values) else _multiply(values)
    for c in components:
        pid=c['component_id'];spec=r.parts.get(pid,PartCost())
        start=len(missing);lines=[];subtotal=Decimal(0)
        def line(category,amount,**detail):
            nonlocal subtotal
            if amount is not None:subtotal+=amount
            lines.append(dict(category=category,cost=None if amount is None else money(amount),**detail))
        quantity=spec.quantity
        if quantity is None:
            try:
                q=Decimal(str(c.get('quantity_as_stated')))
                if not q.is_finite() or q<=0 or q!=q.to_integral_value():raise ValueError()
                quantity=int(q)
            except (ValueError,ArithmeticError):missing.append(pid+':quantity')
        qty=None if quantity is None else Decimal(quantity)
        mass=None;mass_basis=None
        if spec.total_material_kg is not None:
            mass=val(spec.total_material_kg,pid+':total_material_kg');mass_basis='explicit_order_material_mass'
        else:
            plans=c.get('cad_planning',[])
            sizing=plans[0].get('stock_sizing') if len(plans)==1 else None
            selected_stock=next((route.get('stock_scenario_id')
                for i,route in enumerate(c.get('capability_candidates',[]))
                if selected.get(pid)==f'{pid}:capability_candidates:{i}'),None)
            same_stock=(pid not in selected or (sizing and selected_stock is not None
                        and selected_stock==(sizing.get('scenario') or {}).get('scenario_id')))
            if (sizing and sizing.get('status')=='proposed' and sizing.get('mass')
                and sizing['request']['quantity']==quantity and same_stock):
                mass=Decimal(str(sizing['mass']['total_material_kg']))
                if not mass.is_finite() or mass<0:raise ValueError('Invalid stock-sizing mass')
                mass_basis='proposed_CAD_stock_including_declared_kerf'
                assumed.append(pid+':CAD_stock_mass')
            else:missing.append(pid+':total_material_kg (gross stock for this quantity)')
        rate=val(spec.material_rate_per_kg,pid+':material_rate_per_kg')
        line('material',product(mass,rate),total_material_kg=None if mass is None else str(mass),basis=mass_basis)
        route_id=selected.get(pid);steps=[]
        if route_id:
            matches=[route for collection in ('reference_candidates','capability_candidates')
                for i,route in enumerate(c.get(collection,[])) if route_id==f'{pid}:{collection}:{i}']
            if len(matches)!=1:raise ValueError('Selected cost route does not exist: '+route_id)
            steps=matches[0].get('steps',[])
        else:missing.append(pid+':selected_route')
        budgets={op.operation_id:op for op in spec.operations}
        if len(budgets)!=len(spec.operations):raise ValueError('Duplicate operation cost budget')
        expected={s.get('step_id') or f'{route_id}:step:{i+1}' for i,s in enumerate(steps)}
        if set(budgets)-expected:raise ValueError('Operation cost budget does not belong to selected route')
        for i,step in enumerate(steps):
            oid=step.get('step_id') or f'{route_id}:step:{i+1}';op=budgets.get(oid)
            if op is None:
                missing.append(pid+':'+oid+':operation_cost_inputs');line('operation',None,operation_id=oid);continue
            batches=None if quantity is None else Decimal((quantity+op.batch_size-1)//op.batch_size)
            prefix=pid+':'+oid+':'
            get=lambda name:val(getattr(op,name),prefix+name)
            machine_rate=get('machine_rate_per_hour')
            line('machine_processing',product(get('machine_hours_per_piece'),qty,machine_rate),operation_id=oid)
            line('machine_setup',product(get('setup_hours_per_batch'),batches,machine_rate),operation_id=oid,
                 batches=None if batches is None else int(batches))
            for category,fields in [('labor',['labor_rate_per_hour','labor_hours_per_piece','setup_labor_hours_per_batch']),
                                    ('energy',['energy_rate_per_kwh','energy_kwh_per_piece','setup_energy_kwh_per_batch']),
                                    ('tooling',['tooling_cost_per_batch'])]:
                if category in op.machine_rate_includes:
                    if any(getattr(op,k) is not None and getattr(op,k).value!=0 for k in fields):
                        raise ValueError(category+' is both included in machine rate and charged separately')
                    line(category,Decimal(0),operation_id=oid,basis='included_in_machine_rate');continue
                values=[get(k) for k in fields]
                if category=='tooling':amount=product(values[0],batches)
                else:
                    running=product(values[0],values[1],qty);setup=product(values[0],values[2],batches)
                    amount=None if running is None or setup is None else running+setup
                line(category,amount,operation_id=oid)
            for category in ('consumables','subcontract'):
                line(category,product(get(category+'_cost_per_piece'),qty),operation_id=oid)
        direct+=subtotal
        part_results.append(dict(part_id=pid,quantity=quantity,selected_route=route_id,
            status='partial' if len(missing)>start else 'estimated',lines=lines,known_direct_subtotal=money(subtotal),
            direct_cost_per_piece=money(subtotal/qty) if qty and len(missing)==start else None))
    fixed=val(r.project_fixed_cost,'project_fixed_cost')
    overhead=val(r.overhead_percent,'overhead_percent')
    contingency=val(r.contingency_percent,'contingency_percent')
    base=direct+(fixed if fixed is not None else Decimal(0))
    overhead_cost=None if overhead is None else base*overhead/100
    contingency_cost=None if overhead_cost is None or contingency is None else (base+overhead_cost)*contingency/100
    total=None if missing else base+overhead_cost+contingency_cost
    return dict(schema_version='stonair-project-cost-1',currency=r.currency,status='partial' if missing else 'estimated',
        parts=part_results,known_direct_subtotal=money(direct),project_fixed_cost=None if fixed is None else money(fixed),
        overhead_cost=None if missing else money(overhead_cost),contingency_cost=None if missing else money(contingency_cost),
        total_project_cost=None if total is None else money(total),missing_inputs=missing,assumed_inputs=assumed,
        route_selection_basis=selection_basis,request=r.model_dump(mode='json'),
        limitations=['Estimate for declared scope, not a supplier quote or manufacturing approval.',
            'CAD does not supply prices, time budgets, density, tooling or machining approval.',
            'Gross material mass is charged once per part order; internal transfers must not be entered again as purchases.',
            'Time/energy budgets must include applicable rework and yield; none is inferred.',
            'No tax, profit markup, foreign exchange, scheduling or financing costs calculated.',
            'Overhead applies to direct plus fixed costs; contingency applies after overhead. Rounding is presentation-only.'])


def _multiply(values):
    result=Decimal(1)
    for v in values:result*=v
    return result


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--processes',type=Path,required=True)
    parser.add_argument('--cost-inputs',type=Path,required=True)
    parser.add_argument('--routes',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in (args.processes,args.cost_inputs,args.routes) if p}:
        parser.error('Output must differ from inputs')
    read=lambda p:json.loads(p.read_text(encoding='utf-8-sig'))
    result=estimate_project(read(args.processes),read(args.cost_inputs),routes=read(args.routes) if args.routes else None)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],total=result['total_project_cost'],currency=result['currency'])))


if __name__=='__main__':main()
