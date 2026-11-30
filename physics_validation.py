from __future__ import annotations

from math import cos, isclose, pi, radians

from engineering_models import REGISTRY

OPENSTAX_HEAT = 'https://openstax.org/books/university-physics-volume-2/pages/1-4-heat-transfer-specific-heat-and-calorimetry'
OPENSTAX_TRANSFER = 'https://openstax.org/books/university-physics-volume-2/pages/1-6-mechanisms-of-heat-transfer'
OPENSTAX_WORK = 'https://openstax.org/books/university-physics-volume-1/pages/7-1-work'

REFERENCE_CASES = [
    {'model': 'sensible_heat', 'inputs': {'mass': .250, 'specific_heat': 4186, 'temperature_difference': 60.0},
     'output': 'useful_heat', 'expected': 62.8e3, 'rel_tol': .005, 'source': OPENSTAX_HEAT,
     'quote': 'Qw = mwcwΔT = (0.250kg)(4186J/kg°C)(60.0°C) = 62.8kJ (OpenStax University Physics Vol. 2, Example 1.5)'},
    {'model': 'sensible_heat', 'inputs': {'mass': .500, 'specific_heat': 900, 'temperature_difference': 60.0},
     'output': 'useful_heat', 'expected': 27.0e3, 'rel_tol': .005, 'source': OPENSTAX_HEAT,
     'quote': 'QAl = mA1cA1ΔT = (0.500kg)(900J/kg°C)(60.0°C) = 27.0kJ (Example 1.5)'},
    {'model': 'conduction', 'inputs': {'thermal_conductivity': .035, 'area': .950, 'temperature_difference': 35.0,
                                       'wall_thickness': .0250, 'duration': 86400},
     'output': 'heat_rate', 'expected': 46.6, 'rel_tol': .005, 'source': OPENSTAX_TRANSFER,
     'quote': 'P=(0.035W/m·°C)(0.950m2)(35.0°C−0°C)/0.0250m=46.6W (Example 1.10)'},
    {'model': 'conduction', 'inputs': {'thermal_conductivity': .035, 'area': .950, 'temperature_difference': 35.0,
                                       'wall_thickness': .0250, 'duration': 86400},
     'output': 'heat_transfer', 'expected': 4.03e6, 'rel_tol': .005, 'source': OPENSTAX_TRANSFER,
     'quote': 'Q=Pt=(46.6W)(86,400s)=4.03×10^6J (Example 1.10)'},
    {'model': 'operating_power_energy', 'inputs': {'operating_input_power': .0466, 'duration': 86400},
     'output': 'input_energy', 'expected': 4.03e6 / 3.6e6, 'rel_tol': .005, 'source': OPENSTAX_TRANSFER,
     'quote': 'Q=Pt=(46.6W)(86,400s)=4.03×10^6J (Example 1.10): energy = power × time, here 46.6 W for one day in kWh'},
    {'model': 'latent_heat', 'inputs': {'phase_change_mass': 12.1, 'latent_heat': 334e3},
     'output': 'useful_heat', 'expected': 4.03e6, 'rel_tol': .005, 'source': OPENSTAX_TRANSFER,
     'quote': 'Q = mLf with Lf = 334×10^3 J/kg, Q = 4.03×10^6 J, m = 12.1 kg of ice melted (Example 1.10)'},
    {'model': 'force_work', 'inputs': {'force': 75.0 * cos(radians(35.0)), 'travel_length': 25.0},
     'output': 'useful_work', 'expected': 1.54e3, 'rel_tol': .005, 'source': OPENSTAX_WORK,
     'quote': 'constant force of 75.0 N at an angle 35° below the horizontal ... pushes the mower 25.0 m ... 1.54×10^3 J '
              '(Example 7.1; input is the force component along the motion, 75.0 N × cos 35°)'},
]

CHECKS = {
    'operating_power_energy': {'base': {'operating_input_power': 2, 'duration': 3600}, 'output': 'input_energy', 'checks': [
        ('scale', 'duration', 1, 'Energy at constant power is proportional to time'),
        ('scale', 'operating_input_power', 1, 'Energy over a fixed time is proportional to power'),
        ('limit', {'operating_input_power': 1, 'duration': 3600}, 1.0, '1 kW for one hour is 1 kWh by definition'),
        ('limit', {'duration': 0}, 0.0, 'No time, no energy')]},
    'rated_power_scenario': {'base': {'rated_input_power': 10, 'load_factor': .5, 'duration': 3600}, 'output': 'input_energy', 'checks': [
        ('scale', 'load_factor', 1, 'Energy is proportional to the share of rated input drawn'),
        ('limit', {'load_factor': 1}, 10.0, 'At full load the energy equals rated power × time'),
        ('scale', 'duration', 1, 'Energy at constant load is proportional to time')]},
    'work_input_energy': {'base': {'useful_work': 3.6e6, 'efficiency': .8}, 'output': 'input_energy', 'checks': [
        ('limit', {'efficiency': 1}, 1.0, 'A lossless conversion needs exactly the useful work (3.6 MJ = 1 kWh)'),
        ('monotone', 'efficiency', -1, 'A more efficient conversion needs less input'),
        ('scale', 'useful_work', 1, 'Input is proportional to the useful work at fixed efficiency')]},
    'heat_input_energy': {'base': {'useful_heat': 3.6e6, 'efficiency': .8}, 'output': 'input_energy', 'checks': [
        ('limit', {'efficiency': 1}, 1.0, 'A lossless conversion needs exactly the useful heat'),
        ('monotone', 'efficiency', -1, 'A more efficient conversion needs less input')]},
    'specific_energy': {'base': {'mass': 2, 'specific_energy': .5}, 'output': 'input_energy', 'checks': [
        ('scale', 'mass', 1, 'Energy per processed mass scales with the mass processed')]},
    'sensible_heat': {'base': {'mass': 1, 'specific_heat': 900, 'temperature_difference': 10}, 'output': 'useful_heat', 'checks': [
        ('scale', 'mass', 1, 'Heat is extensive in mass'), ('scale', 'temperature_difference', 1, 'Constant specific heat: heat is linear in temperature rise'),
        ('limit', {'temperature_difference': 0}, 0.0, 'No temperature change, no sensible heat')]},
    'latent_heat': {'base': {'phase_change_mass': 1, 'latent_heat': 3.34e5}, 'output': 'useful_heat', 'checks': [
        ('scale', 'phase_change_mass', 1, 'Latent heat is extensive in the mass changing phase')]},
    'conduction': {'base': {'thermal_conductivity': 50, 'area': 1, 'temperature_difference': 10, 'wall_thickness': .01, 'duration': 60},
                   'output': 'heat_rate', 'checks': [
        ('scale', 'wall_thickness', -1, 'Fourier: a thicker wall conducts less, inversely with thickness'),
        ('scale', 'area', 1, 'Heat flow is proportional to the conducting area'),
        ('scale', 'duration', 0, 'The rate does not depend on how long it runs')]},
    'pieces_processing_time': {'base': {'piece_duration': 6, 'accepted_mass': 1, 'mass_per_piece': .1, 'acceptance_yield_mass': 1}, 'output': 'duration', 'checks': [
        ('scale', 'accepted_mass', 1, 'Ten times the demand takes ten times as long'),
        ('limit', {'accepted_mass': .1}, 6.0, 'One accepted piece with no rejects takes one piece time'),
        ('monotone', 'acceptance_yield_mass', -1, 'More rejects mean more pieces to process')]},
    'force_work': {'base': {'force': 100, 'travel_length': 2}, 'output': 'useful_work', 'checks': [
        ('scale', 'force', 1, 'Work is linear in force'), ('scale', 'travel_length', 1, 'Work is linear in displacement')]},
    'rotation_work': {'base': {'torque': 10, 'angle': 2 * pi}, 'output': 'useful_work', 'checks': [
        ('scale', 'angle', 1, 'Work at constant torque is linear in angle'),
        ('limit', {'torque': 1, 'angle': 2 * pi}, 2 * pi, 'One turn at 1 N·m is 2π J')]},
    'feed_time': {'base': {'travel_length': 10, 'feed_speed': 2}, 'output': 'duration', 'checks': [
        ('scale', 'travel_length', 1, 'Time at constant feed is proportional to path length'),
        ('scale', 'feed_speed', -1, 'Doubling the feed halves the time')]},
    'path_process_time': {'base': {'path_length': 1.2, 'feed_speed': .02, 'pierce_count': 3, 'pierce_time': .5}, 'output': 'duration', 'checks': [
        ('limit', {'pierce_count': 0}, 60.0, 'Without pierces only the cutting time remains (1.2 m / 0.02 m/s)'),
        ('monotone', 'pierce_time', 1, 'Longer pierces add time'), ('monotone', 'feed_speed', -1, 'Faster cutting takes less time')]},
    'plate_cut_path': {'base': {'part_length': .3, 'width': .1, 'hole_diameter': .01, 'hole_count': 2}, 'output': 'cut_path_length', 'checks': [
        ('limit', {'hole_count': 0}, .8, 'With no holes the cut path is the rectangle perimeter, 2 × (0.3 + 0.1) m'),
        ('homogeneous', ['part_length', 'width', 'hole_diameter'], 1, 'Scaling every length scales the path by the same factor'),
        ('monotone', 'hole_count', 1, 'Each hole adds its circumference')]},
    'mass_throughput_time': {'base': {'mass': 10, 'mass_rate': 2}, 'output': 'duration', 'checks': [
        ('scale', 'mass', 1, 'Time at constant rate is proportional to mass'), ('scale', 'mass_rate', -1, 'Doubling the rate halves the time')]},
    'count_throughput_time': {'base': {'count': 10, 'count_rate': 2}, 'output': 'duration', 'checks': [
        ('scale', 'count', 1, 'Time at constant rate is proportional to count'), ('scale', 'count_rate', -1, 'Doubling the rate halves the time')]},
    'batch_time': {'base': {'batches': 3, 'cycle_time': 100, 'setup_time': 20}, 'output': 'duration', 'checks': [
        ('limit', {'batches': 1, 'setup_time': 0}, 100.0, 'One batch without setup takes one cycle'),
        ('monotone', 'setup_time', 1, 'Setup adds time')]},
    'reference_mass_time': {'base': {'mass': 2, 'reference_mass': .5, 'reference_duration': 10}, 'output': 'duration', 'checks': [
        ('scale', 'mass', 1, 'This hypothesis scales time linearly with mass'),
        ('limit', {'mass': .5}, 10.0, 'At the reference mass the time is the reference duration')]},
    'rectangular_volume': {'base': {'length': 2, 'width': 3, 'thickness': 4}, 'output': 'volume', 'checks': [
        ('homogeneous', ['length', 'width', 'thickness'], 3, 'Volume scales with the cube of length')]},
    'cylinder_volume': {'base': {'diameter': 2, 'length': 3}, 'output': 'volume', 'checks': [
        ('scale', 'diameter', 2, 'Cross-section area grows with diameter squared'), ('scale', 'length', 1, 'Volume is linear in length')]},
    'mass_from_volume': {'base': {'volume': 2, 'density': 1000}, 'output': 'mass', 'checks': [
        ('scale', 'volume', 1, 'Mass is extensive'), ('scale', 'density', 1, 'Mass is linear in density')]},
    'volume_from_mass': {'base': {'mass': 2, 'density': 1000}, 'output': 'volume', 'checks': [
        ('scale', 'density', -1, 'A denser material occupies less volume for the same mass')]},
    'plate_stock_retention': {'base': {'reference_mass': 1, 'density': 1000, 'width': .1, 'thickness': .01, 'hole_diameter': 0,
                                       'hole_count': 0, 'length_allowance': .2, 'width_allowance': .01, 'thickness_allowance': 0},
                              'output': 'material_retention', 'checks': [
        ('limit', {'length_allowance': 0, 'width_allowance': 0}, 1.0, 'Stock equal to the part leaves nothing to remove'),
        ('monotone', 'length_allowance', -1, 'More stock allowance means less of the stock is retained'),
        ('bound', 0, 1, 'Retention is a fraction of the stock')]},
    'mass_from_count': {'base': {'count': 10, 'mass_per_item': .5}, 'output': 'mass', 'checks': [
        ('scale', 'count', 1, 'Mass of identical items is proportional to their number')]},
    'temperature_rise': {'base': {'initial_temperature': 293.15, 'final_temperature': 303.15}, 'output': 'temperature_difference', 'checks': [
        ('limit', {'final_temperature': 293.15}, 0.0, 'Equal start and end temperatures give no rise')]},
    'batch_mass': {'base': {'mass': 100, 'batch_mass_capacity': 30, 'fill_fraction': .8}, 'output': 'batches', 'checks': [
        ('limit', {'batch_mass_capacity': 100, 'fill_fraction': 1}, 1.0, 'A load equal to one full batch needs one batch')]},
    'single_feed_material_scenario': {'base': {'input_mass': 1, 'material_retention': .8, 'acceptance_yield_mass': .9, 'scrap_share': .5,
                                               'remnant_share': .3, 'addition_mass': 0, 'accumulation_mass': 0}, 'output': 'accepted_mass', 'checks': [
        ('limit', {'material_retention': 1, 'acceptance_yield_mass': 1}, 1.0, 'Without removal or rejects all input is accepted'),
        ('monotone', 'material_retention', 1, 'Retaining more of the input yields more accepted product')]},
    'mass_forward': {'base': {'input_mass': 10, 'yield_fraction': .9}, 'output': 'output_mass', 'checks': [
        ('limit', {'yield_fraction': 1}, 10.0, 'Full yield passes all mass'), ('scale', 'input_mass', 1, 'Output is proportional to input')]},
    'mass_upstream': {'base': {'output_mass': 9, 'yield_fraction': .9}, 'output': 'input_mass', 'checks': [
        ('limit', {'yield_fraction': 1}, 9.0, 'Full yield needs exactly the output mass'), ('monotone', 'yield_fraction', -1, 'Lower yield needs more input')]},
    'operation_backward_mass_demand': {'base': {'accepted_mass': 1, 'material_retention': .8, 'acceptance_yield_mass': .9},
                                       'output': 'required_material_mass', 'checks': [
        ('limit', {'material_retention': 1, 'acceptance_yield_mass': 1}, 1.0, 'Without removal or rejects the demand equals the accepted mass'),
        ('monotone', 'material_retention', -1, 'Removing more material needs more input')]},
}


def _value(output):
    return output if isinstance(output, (int, float)) else output['value']


def check_model(model_id, calculate=None):
    spec = CHECKS.get(model_id)
    if not spec:return {'model': model_id, 'status': 'no_behaviour_checks', 'checks': []}
    calculate = calculate or REGISTRY[model_id].calculate
    base, out = spec['base'], spec['output']
    def run(values):return _value(calculate(dict(values))[out])
    results = []
    for check in spec['checks']:
        kind = check[0]
        try:
            if kind == 'scale':
                _, name, power, why = check
                a = run(base);b = run({**base, name: base[name] * 2})
                ok = isclose(b, a * 2 ** power, rel_tol=1e-9, abs_tol=1e-12)
            elif kind == 'homogeneous':
                _, names, degree, why = check
                a = run(base);b = run({**base, **{n: base[n] * 2 for n in names}})
                ok = isclose(b, a * 2 ** degree, rel_tol=1e-9, abs_tol=1e-12)
            elif kind == 'limit':
                _, overrides, expected, why = check
                ok = isclose(run({**base, **overrides}), expected, rel_tol=1e-9, abs_tol=1e-12)
            elif kind == 'monotone':
                _, name, sign, why = check
                step = base[name] * .1 if base[name] else 1
                ok = (run({**base, name: base[name] + step}) - run(base)) * sign > 0
            elif kind == 'bound':
                _, low, high, why = check
                ok = low <= run(base) <= high
        except (ValueError, ZeroDivisionError, KeyError, TypeError, ArithmeticError) as exc:
            ok, why = False, f'{check[-1]} (raised {type(exc).__name__}: {exc})'
        results.append({'kind': kind, 'passed': bool(ok), 'why': why})
    return {'model': model_id, 'status': 'passed' if all(r['passed'] for r in results) else 'failed', 'checks': results}


def check_references(model_id, calculate=None):
    calculate = calculate or REGISTRY[model_id].calculate
    results = []
    for case in [c for c in REFERENCE_CASES if c['model'] == model_id]:
        got = _value(calculate(dict(case['inputs']))[case['output']])
        results.append({'output': case['output'], 'expected': case['expected'], 'got': got,
                        'passed': isclose(got, case['expected'], rel_tol=case['rel_tol']), 'source': case['source'], 'quote': case['quote']})
    return results


def validation_report():
    report = {}
    for model in REGISTRY.values():
        behaviour = check_model(model.id);references = check_references(model.id)
        report[model.id] = {'behaviour': behaviour, 'external_references': references,
                            'applicability_conditions': list(model.conditions),
                            'status': ('failed' if behaviour['status'] == 'failed' or any(not r['passed'] for r in references) else
                                       'independently_checked' if behaviour['checks'] or references else 'reference_case_only')}
    return report


def cross_check_provisional(model, desired, params, solve):
    checks = []
    own = {i.get('parameter') for i in (getattr(model, 'proposal', None) or {}).get('inputs', [])}
    for name in desired:
        for registered in REGISTRY.values():
            if name not in registered.outputs or not all(k in params for k in registered.inputs):continue
            if not set(registered.inputs) <= own:continue
            try:
                expected, _ = solve(registered, {k: params[k] for k in registered.inputs})
                got = model.solve(params, check_machine=False)[name]
            except (ValueError, TypeError, KeyError, ArithmeticError):continue
            if 'value' not in expected[name] or 'value' not in got:continue
            from app.core.measurements import normalize_measurement
            a = normalize_measurement({'value': expected[name]['value'], 'unit': expected[name]['unit']})['si_base']['value']
            b = normalize_measurement({'value': got['value'], 'unit': got['unit']})['si_base']['value']
            checks.append({'output': name, 'registered_model': registered.id, 'registered': a, 'generated': b,
                           'agrees': isclose(a, b, rel_tol=.01)})
    return {'status': ('contradicts_registered_model' if any(not c['agrees'] for c in checks) else
                       'consistent_with_registered_model' if checks else 'no_independent_reference'),
            'checks': checks, 'certification': 'Provisional: its own sanity cases cannot certify it; agreement is evidence only.'}
