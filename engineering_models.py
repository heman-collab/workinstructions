"""Step 4 physical-model registry. No manufacturer, machine or material constants.

Functions receive scalars in the declared units. Registration is code-only;
neither documents nor AI responses are evaluated as Python/formulas.
"""
from dataclasses import dataclass
from math import ceil, pi
import re
from typing import Callable

HEAT = 'https://openstax.org/books/university-physics-volume-2/pages/1-4-heat-transfer-specific-heat-and-calorimetry'
TRANSFER = 'https://openstax.org/books/university-physics-volume-2/pages/1-6-mechanisms-of-heat-transfer'
WORK = 'https://openstax.org/books/university-physics-volume-1/pages/7-1-work'
POWER = 'https://openstax.org/books/university-physics-volume-1/pages/7-4-power'
SI = 'https://www.bipm.org/en/measurement-units'

@dataclass(frozen=True)
class Parameter:
    unit: str
    positive: bool = True
    maximum: float | None = None
    kind: str | None = None

@dataclass(frozen=True)
class PhysicalModel:
    id: str
    category: str
    inputs: dict[str, Parameter]
    outputs: dict[str, str]
    equation: str
    conditions: tuple[str, ...]
    calculate: Callable
    source: str
    limitation: str

REGISTRY: dict[str, PhysicalModel] = {}
def register(model):
    if model.id in REGISTRY: raise ValueError('Duplicate physical model')
    REGISTRY[model.id] = model

def p(unit, positive=True, maximum=None, kind=None):
    return Parameter(unit, positive, maximum, kind)

def add(id, category, inputs, outputs, equation, conditions, calculate, source=SI, limitation='Idealized model; applicability and source inputs must be checked.'):
    register(PhysicalModel(id, category, inputs, outputs, equation, tuple(conditions), calculate, source, limitation))

add('mass_from_count','mass_balance',{'count':p('piece'),'mass_per_item':p('kg/piece')},
    {'mass':'kg'},'m = N × m_item',['same_item_basis'],lambda x:{'mass':x['count']*x['mass_per_item']})
add('mass_forward','mass_balance',{'input_mass':p('kg'),'yield_fraction':p('1',maximum=1)},
    {'output_mass':'kg','loss_mass':'kg'},'m_out = m_in × yield; loss = m_in − m_out',['yield_includes_all_mass_exits'],
    lambda x:{'output_mass':x['input_mass']*x['yield_fraction'],'loss_mass':x['input_mass']*(1-x['yield_fraction'])})
add('mass_upstream','mass_balance',{'output_mass':p('kg'),'yield_fraction':p('1',maximum=1)},
    {'input_mass':'kg','loss_mass':'kg'},'m_in = m_out / yield; loss = m_in − m_out',['yield_includes_all_mass_exits'],
    lambda x:{'input_mass':x['output_mass']/x['yield_fraction'],'loss_mass':x['output_mass']*(1/x['yield_fraction']-1)})
add('mass_closure','mass_balance',{'input_mass':p('kg',False),'output_mass':p('kg',False),'loss_mass':p('kg',False),'accumulation_mass':p('kg',False)},
    {'closure_residual':'kg'},'residual = input − output − loss − accumulation',['same_control_volume_and_period'],
    lambda x:{'closure_residual':x['input_mass']-x['output_mass']-x['loss_mass']-x['accumulation_mass']},
    limitation='Residual may be signed. Nonzero residual is a failed mass closure, not lost mass inferred from thin air.')
add('rectangular_volume','geometry',{'length':p('m'),'width':p('m'),'thickness':p('m')},
    {'volume':'m**3'},'V = length × width × thickness',['solid_rectangular_geometry'],lambda x:{'volume':x['length']*x['width']*x['thickness']})
add('cylinder_volume','geometry',{'diameter':p('m'),'length':p('m')},
    {'volume':'m**3'},'V = π diameter² length / 4',['solid_circular_cylinder'],lambda x:{'volume':pi*x['diameter']**2*x['length']/4})
add('mass_from_volume','geometry',{'volume':p('m**3'),'density':p('kg/m**3')},
    {'mass':'kg'},'m = density × volume',['density_matches_material_state'],lambda x:{'mass':x['volume']*x['density']})
add('volume_from_mass','geometry',{'mass':p('kg'),'density':p('kg/m**3')},
    {'volume':'m**3'},'V = mass / density',['density_matches_material_state'],lambda x:{'volume':x['mass']/x['density']})
add('batch_mass','batch_capacity',{'mass':p('kg'),'batch_mass_capacity':p('kg'),'fill_fraction':p('1',maximum=1)},
    {'batches':'1','effective_batch_mass':'kg'},'capacity = rated capacity × fill; batches = ceil(mass / capacity)',
    ['batch_capacity_applies_to_material'],lambda x:{'batches':ceil(x['mass']/(x['batch_mass_capacity']*x['fill_fraction'])),'effective_batch_mass':x['batch_mass_capacity']*x['fill_fraction']})
add('batch_volume','batch_capacity',{'volume':p('m**3'),'batch_volume_capacity':p('m**3'),'fill_fraction':p('1',maximum=1)},
    {'batches':'1'},'batches = ceil(volume / (batch volume × fill))',['batch_capacity_applies_to_material'],
    lambda x:{'batches':ceil(x['volume']/(x['batch_volume_capacity']*x['fill_fraction']))})
add('batch_time','time',{'batches':p('1'),'cycle_time':p('s'),'setup_time':p('s',False)},
    {'duration':'s'},'t = batches × cycle time + setup',['serial_batches_same_cycle'],lambda x:{'duration':x['batches']*x['cycle_time']+x['setup_time']})
add('mass_throughput_time','throughput',{'mass':p('kg'),'mass_rate':p('kg/s')},
    {'duration':'s'},'t = mass / mass rate',['rate_applies_to_material_and_configuration'],lambda x:{'duration':x['mass']/x['mass_rate']})
add('count_throughput_time','throughput',{'count':p('piece'),'count_rate':p('piece/s')},
    {'duration':'s'},'t = count / count rate',['rate_applies_to_material_and_configuration'],lambda x:{'duration':x['count']/x['count_rate']})
add('feed_time','time',{'travel_length':p('m'),'feed_speed':p('m/s')},
    {'duration':'s'},'t = path length / feed speed',['constant_feed_excludes_acceleration_and_setup'],lambda x:{'duration':x['travel_length']/x['feed_speed']})
add('pieces_processing_time','time',{'piece_duration':p('s'),'accepted_mass':p('kg'),'mass_per_piece':p('kg'),'acceptance_yield_mass':p('1',maximum=1)},
    {'duration':'s'},'t = time per piece x accepted mass / (mass per piece x acceptance yield)',['same_workload_for_every_piece'],
    lambda x:{'duration':x['piece_duration']*x['accepted_mass']/(x['mass_per_piece']*x['acceptance_yield_mass'])},SI,
    'Every processed piece, including rejects, takes the same time; setup and changeover are not included.')
add('force_work','mechanical_work',{'force':p('N'),'travel_length':p('m')},
    {'useful_work':'J'},'W = force × displacement',['constant_force_parallel_to_motion'],lambda x:{'useful_work':x['force']*x['travel_length']},WORK)
add('rotation_work','mechanical_work',{'torque':p('N*m'),'angle':p('radian',kind='angle')},
    {'useful_work':'J'},'W = torque × angle',['constant_torque'],lambda x:{'useful_work':x['torque']*x['angle']},WORK)
add('temperature_rise','heat_transfer',{'initial_temperature':p('K',False,kind='temperature'),'final_temperature':p('K',False,kind='temperature')},
    {'temperature_difference':'K'},'ΔT = final − initial',['heating_without_temperature_reversal'],lambda x:{'temperature_difference':x['final_temperature']-x['initial_temperature']},HEAT)
add('sensible_heat','heat_transfer',{'mass':p('kg'),'specific_heat':p('J/kg/K'),'temperature_difference':p('K',False,kind='temperature_difference')},
    {'useful_heat':'J'},'Q = mass × specific heat × ΔT',['constant_specific_heat_no_phase_change'],
    lambda x:{'useful_heat':x['mass']*x['specific_heat']*x['temperature_difference']},HEAT,'Product sensible heat only; excludes equipment heat, evaporation and losses.')
add('latent_heat','heat_transfer',{'phase_change_mass':p('kg'),'latent_heat':p('J/kg')},
    {'useful_heat':'J'},'Q = phase-change mass × latent heat',['single_phase_change_at_stated_conditions'],lambda x:{'useful_heat':x['phase_change_mass']*x['latent_heat']},HEAT)
add('conduction','heat_transfer',{'thermal_conductivity':p('W/m/K'),'area':p('m**2'),'temperature_difference':p('K',False,kind='temperature_difference'),'wall_thickness':p('m'),'duration':p('s',False)},
    {'heat_rate':'W','heat_transfer':'J'},'P = k A ΔT / thickness; Q = P t',['steady_one_dimensional_conduction'],
    lambda x:{'heat_rate':x['thermal_conductivity']*x['area']*x['temperature_difference']/x['wall_thickness'],'heat_transfer':x['thermal_conductivity']*x['area']*x['temperature_difference']/x['wall_thickness']*x['duration']},TRANSFER)
add('work_input_energy','energy',{'useful_work':p('J',False),'efficiency':p('1',maximum=1)},
    {'input_energy':'kWh'},'E_in = useful work / efficiency / 3,600,000',['efficiency_matches_energy_boundary'],lambda x:{'input_energy':x['useful_work']/x['efficiency']/3600000},POWER)
add('heat_input_energy','energy',{'useful_heat':p('J',False),'efficiency':p('1',maximum=1)},
    {'input_energy':'kWh'},'E_in = useful heat / efficiency / 3,600,000',['efficiency_matches_energy_boundary'],lambda x:{'input_energy':x['useful_heat']/x['efficiency']/3600000},POWER,'Efficiency is a conversion efficiency ≤1; heat-pump COP requires a different model.')
add('operating_power_energy','energy',{'operating_input_power':p('kW',False,kind='power'),'duration':p('s',False)},
    {'input_energy':'kWh'},'E_in = operating electrical power × duration / 3600',['constant_average_input_power'],lambda x:{'input_energy':x['operating_input_power']*x['duration']/3600},POWER)
add('rated_power_scenario','energy',{'rated_input_power':p('kW',kind='power'),'load_factor':p('1',False,maximum=1),'duration':p('s',False)},
    {'input_energy':'kWh'},'E_in = rated electrical input × load factor × duration / 3600',['load_factor_applies_to_electrical_input'],lambda x:{'input_energy':x['rated_input_power']*x['load_factor']*x['duration']/3600},POWER,'Nameplate scenario, not measured consumption; transient overloads and auxiliary loads may be excluded.')
add('specific_energy','energy',{'mass':p('kg'),'specific_energy':p('kWh/kg')},
    {'input_energy':'kWh'},'E = processed mass × applicable specific energy',['specific_energy_matches_process_material_boundary'],lambda x:{'input_energy':x['mass']*x['specific_energy']},POWER)

# what each energy model covers; whole-machine input already includes the useful work
NOT_MODELLED=['setup and changeover','idle and standby between parts',
              'separately supplied auxiliaries (e.g. chiller, extraction, compressed air, assist gas)']
ENERGY_BOUNDARIES={
    'operating_power_energy':{'class':'whole_machine_input','quantity_basis':'average electrical input over the processing duration',
        'covers':'Electrical input of the machine as described by the power value'},
    'rated_power_scenario':{'class':'whole_machine_input','quantity_basis':'rated electrical input x load factor over the processing duration',
        'covers':'Nameplate electrical input scaled by an assumed load factor; a scenario, not measured demand'},
    'work_input_energy':{'class':'useful_energy_conversion','quantity_basis':'useful work / conversion efficiency',
        'covers':'Useful mechanical work only, converted to input energy through the stated efficiency; no machine base load'},
    'heat_input_energy':{'class':'useful_energy_conversion','quantity_basis':'useful heat / conversion efficiency',
        'covers':'Useful heat only, converted to input energy through the stated efficiency; no machine base load'},
    'specific_energy':{'class':'specific_energy','quantity_basis':'processed mass x specific energy',
        'covers':'Whatever the specific-energy source includes; its boundary must match this process and material'}}
AUXILIARY_WORDS=r'\b(?:includ\w*|total|chiller|extraction|compress\w*|auxiliar\w*|cooling unit|dust collector|whole machine)\b'

def energy_boundary(model_id, inputs):
    """What an energy result covers and what it leaves out."""
    if model_id not in ENERGY_BOUNDARIES:return None
    record={**ENERGY_BOUNDARIES[model_id],'phases_included':['processing for the calculated duration'],'not_modelled':list(NOT_MODELLED)}
    for name in ('operating_input_power','rated_input_power','efficiency','specific_energy'):
        value=inputs.get(name)
        if not isinstance(value,dict):continue
        quote=str((value.get('evidence') or {}).get('quote') or '')
        record['input_origin']={'parameter':name,'origin':value.get('origin'),'quote':quote[:300] or None}
        if value.get('role')=='laser_source_input':
            # derived from laser output / stated efficiency: laser source only
            record.update({'class':'laser_source_input','derivation':value.get('derivation'),
                'covers':'Laser source electrical input only, from stated laser output and stated efficiency'})
            record['not_modelled']=record['not_modelled']+['chiller, motion drives and extraction (outside the laser source)']
        if value.get('role')=='main_drive_rating':
            record.update({'class':'main_drive_lower_bound',
                'covers':'Main drive (spindle or main motor) rating only; other drives, auxiliaries and motor losses are excluded, so this is a lower bound'})
            record['not_modelled']=record['not_modelled']+['other drives and motor or drive losses (main drive rating only)']
        if quote and re.search(r'\b(?:exclud\w*|without|except|not\s+includ\w*)\b',quote,re.I):
            record['source_states_exclusions']=quote[:300]
        elif quote and re.search(AUXILIARY_WORDS,quote,re.I):
            record['source_states_inclusions']=quote[:300]
            record['not_modelled']=[v for v in record['not_modelled'] if not v.startswith('separately supplied')]
        break
    return record

def operation_ledger(x):
    available = x['input_mass'] + x['addition_mass']
    formed = x['accepted_mass'] + x['rejected_mass']
    if available <= 0 or formed <= 0:
        raise ValueError('Positive available and formed mass needed to define both yield ratios')
    return {**x, 'formed_mass': formed,
            'material_retention': formed / available,
            'acceptance_yield_mass': x['accepted_mass'] / formed,
            'closure_residual': available - formed - x['scrap_mass'] - x['remnant_mass'] - x['loss_mass'] - x['accumulation_mass']}


add('operation_material_ledger','mass_balance',
    {name:p('kg',False) for name in ('input_mass','addition_mass','accepted_mass','rejected_mass',
                                    'scrap_mass','remnant_mass','loss_mass','accumulation_mass')},
    {**{name:'kg' for name in ('input_mass','addition_mass','accepted_mass','rejected_mass','scrap_mass',
                             'remnant_mass','loss_mass','accumulation_mass','formed_mass','closure_residual')},
     'material_retention':'1','acceptance_yield_mass':'1'},
    'available = input + additions; formed = accepted + rejected; retention = formed / available; '
    'mass acceptance = accepted / formed; residual = available - formed - scrap - remnants - losses - accumulation',
    ['same_material_boundary_and_run','disjoint_mass_destinations','rejected_mass_not_already_in_scrap'],operation_ledger,
    limitation='Material retention includes formed rejected parts. Mass acceptance is not count acceptance. Requires explicit disjoint streams, including stated zeros. No waste disposition or empirical rates inferred.')


def backward_operation_mass(x):
    formed = x['accepted_mass'] / x['acceptance_yield_mass']
    required = formed / x['material_retention']
    return {'accepted_mass':x['accepted_mass'],'formed_mass':formed,'required_material_mass':required,
            'rejected_mass':formed-x['accepted_mass'],'unretained_mass':required-formed,
            'material_retention':x['material_retention'],'acceptance_yield_mass':x['acceptance_yield_mass']}


def forward_operation_mass(x):
    available = x['input_mass'] + x['addition_mass']
    if available <= 0:
        raise ValueError('Positive available mass needed to define material retention')
    formed = available - x['scrap_mass'] - x['remnant_mass'] - x['loss_mass'] - x['accumulation_mass']
    accepted = formed * x['acceptance_yield_mass']
    return {**x,'formed_mass':formed,'accepted_mass':accepted,'rejected_mass':formed-accepted,
            'material_retention':formed/available,'closure_residual':available-formed-x['scrap_mass']-x['remnant_mass']-x['loss_mass']-x['accumulation_mass']}


add('operation_forward_material','mass_balance',
    {**{name:p('kg',False) for name in ('input_mass','addition_mass','scrap_mass','remnant_mass','loss_mass','accumulation_mass')},
     'acceptance_yield_mass':p('1',False,maximum=1)},
    {**{name:'kg' for name in ('input_mass','addition_mass','scrap_mass','remnant_mass','loss_mass','accumulation_mass',
                             'formed_mass','accepted_mass','rejected_mass','closure_residual')},
     'material_retention':'1','acceptance_yield_mass':'1'},
    'formed = input + additions - scrap - remnants - losses - accumulation; accepted = formed × mass acceptance; '
    'rejected = formed - accepted; material retention = formed / (input + additions)',
    ['same_material_boundary_and_run','disjoint_mass_destinations','acceptance_is_mass_based','retention_precedes_acceptance'],
    forward_operation_mass,limitation='Removed streams and mass acceptance must be supplied or separately calculated. No geometric waste, rework recovery or default acceptance inferred.')


add('operation_backward_mass_demand','mass_balance',
    {'accepted_mass':p('kg',False),'material_retention':p('1',maximum=1),'acceptance_yield_mass':p('1',maximum=1)},
    {'accepted_mass':'kg','formed_mass':'kg','required_material_mass':'kg','rejected_mass':'kg','unretained_mass':'kg',
     'material_retention':'1','acceptance_yield_mass':'1'},
    'formed = accepted / mass acceptance; required = formed / material retention; rejected = formed - accepted; unretained = required - formed',
    ['same_material_boundary_and_run','acceptance_is_mass_based','retention_precedes_acceptance'],backward_operation_mass,
    limitation='Required material includes all additions; allocation across feeds must be explicit. Unretained mass has no assumed scrap/remnant/loss split. No default yield and no integer procurement rounding.')

add('acceptance_count_balance','quality',{'processed_count':p('piece'),'accepted_count':p('piece',False)},
    {'accepted_count':'piece','rejected_count':'piece','acceptance_yield_count':'1'},
    'count acceptance = accepted count / processed count; rejected count = processed count - accepted count',
    ['same_population_and_inspection_boundary'],
    lambda x:{'accepted_count':x['accepted_count'],'rejected_count':x['processed_count']-x['accepted_count'],
              'acceptance_yield_count':x['accepted_count']/x['processed_count']},
    limitation='Count-based quality yield; not interchangeable with mass acceptance unless equal piece mass is separately established.')


def plate_stock_retention(x):
    """Representative flat geometry; no material/manufacturer-specific constants."""
    if x['hole_count'] != int(x['hole_count']):raise ValueError('Hole count must be integral')
    if x['hole_diameter'] >= x['width']:raise ValueError('Hole diameter must be smaller than plate width')
    hole_volume=x['hole_count']*pi*x['hole_diameter']**2*x['thickness']/4
    length=(x['reference_mass']/x['density']+hole_volume)/(x['width']*x['thickness'])
    if x['hole_count']*x['hole_diameter']>length:raise ValueError('Assumed single-row holes cannot fit the derived length')
    stock_length=length+x['length_allowance']
    stock_width=x['width']+x['width_allowance']
    stock_thickness=x['thickness']+x['thickness_allowance']
    stock_mass=stock_length*stock_width*stock_thickness*x['density']
    return {'part_length':length,'stock_length':stock_length,'stock_width':stock_width,'stock_thickness':stock_thickness,
        'stock_mass':stock_mass,'hole_mass':hole_volume*x['density'],'removed_mass':stock_mass-x['reference_mass'],
        'material_retention':x['reference_mass']/stock_mass}


add('plate_stock_retention','geometry',
    {'reference_mass':p('kg'),'density':p('kg/m**3'),'width':p('m'),'thickness':p('m'),
     'hole_diameter':p('m',False),'hole_count':p('1',False),
     'length_allowance':p('m',False),'width_allowance':p('m',False),'thickness_allowance':p('m',False)},
    {'part_length':'m','stock_length':'m','stock_width':'m','stock_thickness':'m','stock_mass':'kg',
     'hole_mass':'kg','removed_mass':'kg','material_retention':'1'},
    'net volume = reference mass / density; length = (net volume + through-hole volume)/(width*thickness); '
    'stock mass = density*(length+allowance)*(width+allowance)*(thickness+allowance); retention = net mass/stock mass',
    ['uniform_rectangular_plate_and_nonoverlapping_round_through_holes','density_matches_material_state'],plate_stock_retention,
    limitation='Representative hypothetical geometry unless sourced; no nesting optimization, bend allowance or actual hole-position validation.')

# Workload for profile cutting (brief finding 9): the time follows the cut path the
# part geometry demands, so the same finished mass with a different outline or
# hole pattern takes a different time.
add('plate_cut_path','geometry',
    {'part_length':p('m'),'width':p('m'),'hole_diameter':p('m',False),'hole_count':p('1',False)},
    {'cut_path_length':'m','pierce_count':'1'},
    'cut path = 2 × (part length + width) + hole count × π × hole diameter; pierces = 1 + hole count',
    ['outline_and_each_round_hole_cut_once'],
    lambda x:{'cut_path_length':2*(x['part_length']+x['width'])+x['hole_count']*pi*x['hole_diameter'],'pierce_count':1+x['hole_count']},
    limitation='One outline and round holes, each cut once with one pierce; no common-line cutting, lead-ins, micro-joints or nesting.')
add('path_process_time','time',
    {'path_length':p('m'),'feed_speed':p('m/s'),'pierce_count':p('1',False),'pierce_time':p('s',False)},
    {'duration':'s','cutting_time':'s','pierce_total_time':'s'},
    't = path length / feed speed + pierces × pierce time',
    ['constant_feed_excludes_acceleration_and_setup','feed_speed_matches_material_and_thickness'],
    lambda x:{'cutting_time':x['path_length']/x['feed_speed'],'pierce_total_time':x['pierce_count']*x['pierce_time'],
              'duration':x['path_length']/x['feed_speed']+x['pierce_count']*x['pierce_time']},
    limitation='Steady cutting speed; acceleration, rapid traverse between features, loading and setup are not included.')


def fractional_operation(x):
    if x['scrap_share']+x['remnant_share']>1:raise ValueError('Scrap and remnant shares exceed removed mass')
    formed=x['input_mass']*x['material_retention'];removed=x['input_mass']-formed
    accepted=formed*x['acceptance_yield_mass']
    return {'input_mass':x['input_mass'],'accepted_mass':accepted,'rejected_mass':formed-accepted,
        'scrap_mass':removed*x['scrap_share'],'remnant_mass':removed*x['remnant_share'],
        'loss_mass':removed*(1-x['scrap_share']-x['remnant_share']),
        'material_retention':x['material_retention'],'acceptance_yield_mass':x['acceptance_yield_mass'],
        'addition_mass':x['addition_mass'],'accumulation_mass':x['accumulation_mass'],
        'closure_residual':x['addition_mass']-x['accumulation_mass']}


def single_feed_scenario(x):
    if x['addition_mass']!=0 or x['accumulation_mass']!=0:
        raise ValueError('This scenario model requires explicitly zero additions/accumulation; use a multi-feed model otherwise')
    return fractional_operation(x)


add('single_feed_material_scenario','mass_balance',
    {'input_mass':p('kg'),'material_retention':p('1',maximum=1),'acceptance_yield_mass':p('1',maximum=1),
     'scrap_share':p('1',False,maximum=1),'remnant_share':p('1',False,maximum=1),
     'addition_mass':p('kg',False),'accumulation_mass':p('kg',False)},
    {**{k:'kg' for k in ('input_mass','accepted_mass','rejected_mass','scrap_mass','remnant_mass','loss_mass','addition_mass','accumulation_mass','closure_residual')},
     'material_retention':'1','acceptance_yield_mass':'1'},
    'formed=input*retention; removed=input-formed; accepted=formed*acceptance; rejects=formed-accepted; '
    'scrap=removed*scrap_share; remnant=removed*remnant_share; other loss=removed*(1-scrap_share-remnant_share)',
    ['single_feed_without_additions_or_accumulation','same_material_boundary_and_run','disjoint_mass_destinations','acceptance_is_mass_based'],single_feed_scenario,
    limitation='Removal partition and quality acceptance remain explicit scenario assumptions; this is not a geometry or reject-rate prediction.')

add('reference_mass_time','time',{'mass':p('kg'),'reference_mass':p('kg'),'reference_duration':p('s')},
    {'duration':'s'},'duration = mass/reference_mass * reference_duration',
    ['linear_expected_workload_scaling'],lambda x:{'duration':x['mass']/x['reference_mass']*x['reference_duration']},
    limitation='Continuous expected-workload scenario; no integer batch rounding, setup, queue or changeover unless included explicitly in reference duration.')


def catalog():
    return [{'id':m.id,'category':m.category,'inputs':{k:v.unit for k,v in m.inputs.items()},'outputs':m.outputs,
             'conditions':m.conditions,'equation':m.equation,'source':m.source,'limitation':m.limitation} for m in REGISTRY.values()]
