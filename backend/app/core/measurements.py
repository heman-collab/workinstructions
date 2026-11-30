"""Domain-independent, scalar physical measurements. No machine or part catalog.

Units establish dimensions, not specification meaning or production suitability.
Pint supplies unit definitions; this layer preserves attribution and rejects
incompatible dimensions. Registry definitions are fixed at startup.
"""
from __future__ import annotations

import math
import re
import tokenize
from functools import lru_cache
from typing import Any

import pint
from pydantic import BaseModel, ConfigDict, Field, field_validator

VERSION = 'stonair-measurements-2'
_REGISTRY = pint.UnitRegistry(autoconvert_offset_to_baseunit=False)
# Production counts must not silently cancel against dimensionless ratios.
_REGISTRY.define('stonair_piece = [item]')

_ALIASES = {
    'pcs': 'stonair_piece', 'pc': 'stonair_piece', 'piece': 'stonair_piece',
    'pieces': 'stonair_piece', 'items': 'stonair_piece', 'item': 'stonair_piece',
    'count': 'stonair_piece', 'counts': 'stonair_piece', 'ea': 'stonair_piece', 'each': 'stonair_piece',
    'kwh': 'kWh', 'kw': 'kW', 'hrs': 'hour', 'mins': 'minute',
    'm2': 'm**2', 'm3': 'm**3', 'mm2': 'mm**2', 'mm3': 'mm**3',
    'cm2': 'cm**2', 'cm3': 'cm**3', 'sqm': 'm**2',
    '°C': 'degC', '°F': 'degF', '℃': 'degC', '℉': 'degF',
    'sti': 'stonair_piece', 'stitches': 'stonair_piece',
}
# Preferred engineering units; this is a quantity vocabulary, not a machine list.
# Other registered dimensions remain usable with their SI base representation.
KIND_UNITS = {
    'mass': 'kg', 'length': 'm', 'area': 'm**2', 'volume': 'm**3',
    'duration': 's', 'temperature': 'K', 'temperature_difference': 'delta_degC',
    'energy': 'kWh', 'torque': 'N*m', 'power': 'kW', 'apparent_power': 'kVA', 'force': 'N',
    'pressure': 'Pa', 'density': 'kg/m**3', 'speed': 'm/s',
    'acceleration': 'm/s**2', 'mass_flow': 'kg/hour', 'volume_flow': 'm**3/hour',
    'area_rate': 'm**2/hour', 'count': 'stonair_piece',
    'count_rate': 'stonair_piece/minute', 'specific_energy': 'kWh/kg',
    'energy_per_item': 'kWh/stonair_piece', 'voltage': 'V', 'current': 'A',
    'electric_charge': 'A*hour', 'resistance': 'ohm', 'frequency': 'Hz',
    'angular_speed': 'radian/s', 'ratio': 'dimensionless', 'angle': 'radian',
    'amount_of_substance': 'mol', 'luminous_intensity': 'cd',
    'mass_per_item': 'kg/stonair_piece',
}

# SI quantity dimensions (BIPM SI Brochure, section on quantity dimensions).
# [item] is an additional application tag, not an eighth SI base dimension.
BASE_DIMENSIONS = {'mass':'M', 'length':'L', 'time':'T', 'current':'I',
                   'temperature':'Θ', 'substance':'N', 'luminosity':'J'}


class MeasurementError(ValueError):
    pass


class Measurement(BaseModel):
    """One supplied observation; role/model attribution is never inferred from units."""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    value: float
    unit: str = Field(min_length=1, max_length=128)
    quantity_kind: str | None = Field(default=None, max_length=80)
    role: str | None = Field(default=None, max_length=120)
    subject_id: str | None = Field(default=None, max_length=256)
    source: dict[str, Any] = Field(default_factory=dict)
    basis: str | None = Field(default=None, max_length=1000)

    @field_validator('value', mode='before')
    @classmethod
    def scalar_number(cls, value):
        if isinstance(value, bool):
            raise ValueError('Boolean is not a physical measurement')
        return value


def _unit_expression(unit: str) -> str:
    if not isinstance(unit, str) or not unit.strip() or len(unit) > 128:
        raise MeasurementError('A nonempty unit expression of at most 128 characters is required')
    unit = unit.strip().replace('²', '**2').replace('³', '**3').replace('·', '*').replace('×', '*')
    unit = unit.replace('−', '-').replace('^', '**')
    unit = re.sub(r'\bper\b', '/', unit)
    unit = re.sub(r'[^\W\d][\w]*|[°][CF]|[℃℉]', lambda m: _ALIASES.get(m[0], m[0]), unit)
    if not re.fullmatch(r'[\w\s*/()%°+\-]+', unit, re.UNICODE):
        raise MeasurementError('Unsupported characters in unit expression')
    # Reject arbitrary scale expressions, huge powers and parser-heavy nesting.
    if len(re.findall(r'[A-Za-z_]+', unit)) > 16 or unit.count('(') > 4:
        raise MeasurementError('Unit expression is too complex')
    without_exponents = re.sub(r'\*\*\s*[+-]?[0-6](?!\d)', '', unit)
    # Reciprocal SI units (1/m, 1/s) have a unity numerator, not a scale factor.
    without_exponents = re.sub(r'(?<![\w.])1(?=\s*/)', '', without_exponents)
    if re.search(r'\d', without_exponents) and without_exponents.strip() != '1':
        raise MeasurementError('Use a separate numeric value; supported integer unit exponents are -6..6')
    return unit


@lru_cache(maxsize=512)
def _unit(unit: str):
    try:
        return _REGISTRY.Unit(_unit_expression(unit))
    except (pint.errors.PintError, ValueError, TypeError, AssertionError, tokenize.TokenError) as exc:
        raise MeasurementError(f'Unknown or invalid unit: {unit}') from exc


def _number(value) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise MeasurementError('Measurement calculation is not finite')
    return number


def normalize_measurement(observation: Measurement | dict, target_unit: str | None = None) -> dict:
    record = observation if isinstance(observation, Measurement) else Measurement.model_validate(observation)
    unit = _unit(record.unit)
    kind = record.quantity_kind
    if kind is not None:
        if kind not in KIND_UNITS:
            raise MeasurementError(f'Unknown quantity kind: {kind}; omit it for other registered dimensions')
        if unit.dimensionality != _unit(KIND_UNITS[kind]).dimensionality:
            raise MeasurementError(f'{record.unit} is incompatible with quantity kind {kind}')
    is_delta = 'delta_' in str(unit)
    if kind == 'temperature_difference' and str(unit) not in {'kelvin', 'delta_degree_Celsius', 'delta_degree_Fahrenheit'}:
        raise MeasurementError('Temperature differences require K or explicit delta_degC/delta_degF')
    if kind == 'temperature' and is_delta:
        raise MeasurementError('A temperature difference is not an absolute temperature')
    possible = [name for name, preferred in KIND_UNITS.items() if _unit(preferred).dimensionality == unit.dimensionality]
    if unit.dimensionality == _unit('K').dimensionality:
        possible = ['temperature_difference' if is_delta or kind == 'temperature_difference' else 'temperature']
    resolved_kind = kind or (possible[0] if len(possible) == 1 else None)
    apparent = 'volt_ampere' in str(unit)
    if unit.dimensionality == _unit('W').dimensionality:
        if apparent and kind == 'power':
            raise MeasurementError('Apparent power requires power factor before conversion to real power')
        if kind == 'apparent_power' and not apparent:
            raise MeasurementError('Apparent power must be supplied in VA units')
        resolved_kind = kind or ('apparent_power' if apparent else 'power')
    quantity = _REGISTRY.Quantity(record.value, unit)
    if resolved_kind == 'temperature' and quantity.to('K').magnitude < 0:
        raise MeasurementError('Absolute temperature is below zero kelvin')
    try:
        if target_unit is not None:
            target = _unit(target_unit)
            if unit.dimensionality == _unit('W').dimensionality and apparent != ('volt_ampere' in str(target)):
                raise MeasurementError('VA and W require an explicit power-factor calculation, not unit conversion')
            if resolved_kind == 'temperature_difference' and str(target) not in {'kelvin', 'delta_degree_Celsius', 'delta_degree_Fahrenheit'}:
                raise MeasurementError('Convert temperature differences only to delta units or K')
            if resolved_kind == 'temperature' and 'delta_' in str(target):
                raise MeasurementError('Cannot convert absolute temperature to a temperature difference')
            converted = quantity.to(target)
        elif resolved_kind:
            converted = quantity.to(_unit(KIND_UNITS[resolved_kind]))
        else:
            converted = quantity.to_base_units()
    except pint.errors.PintError as exc:
        raise MeasurementError(f'Incompatible conversion: {record.unit} to {target_unit}') from exc
    return {
        'status': 'normalized', 'schema_version': VERSION,
        'original': record.model_dump(),
        'value': _number(converted.magnitude), 'unit': str(converted.units),
        'quantity_kind': resolved_kind, 'possible_quantity_kinds': possible,
        'dimensions': {str(k).strip('[]'): float(v) for k, v in unit.dimensionality.items()},
        'si_base': {'value': _number(quantity.to_base_units().magnitude),
                    'unit': str(quantity.to_base_units().units)},
        'dimension_formula': ' '.join(f"{BASE_DIMENSIONS.get(str(k).strip('[]'), str(k))}^{v}"
                                     for k,v in unit.dimensionality.items()) or '1',
        'semantic_status': 'declared' if kind else 'dimension_only',
        'suitability': 'unit_validated_only; model attribution and operating meaning unverified',
    }


def calculate_measurements(left: Measurement | dict, right: Measurement | dict, *, operation: str,
                           target_unit: str | None = None, result_kind: str | None = None) -> dict:
    """Explicit dimensional arithmetic; not automatic energy or process inference."""
    a = normalize_measurement(left)
    b = normalize_measurement(right)
    if 'apparent_power' in {a['quantity_kind'], b['quantity_kind']}:
        raise MeasurementError('Apparent-power arithmetic needs an explicit power-factor model')
    if 'temperature' in {a['quantity_kind'], b['quantity_kind']}:
        raise MeasurementError('Arithmetic on absolute temperatures needs an explicit temperature-difference model')
    if operation in {'add', 'subtract'}:
        for field in ('quantity_kind', 'role', 'subject_id', 'basis'):
            if a['original'].get(field) != b['original'].get(field):
                raise MeasurementError(f'Addition/subtraction requires matching {field}')
    x = _REGISTRY.Quantity(a['value'], a['unit'])
    y = _REGISTRY.Quantity(b['value'], b['unit'])
    try:
        if operation == 'multiply': value = x * y
        elif operation == 'divide': value = x / y
        elif operation == 'add': value = x + y
        elif operation == 'subtract': value = x - y
        else: raise MeasurementError('Supported operations: add, subtract, multiply, divide')
    except (pint.errors.PintError, ZeroDivisionError) as exc:
        raise MeasurementError('Incompatible arithmetic or division by zero') from exc
    inferred = result_kind
    metadata = {}
    if operation in {'add', 'subtract'}:
        inferred = inferred or a['quantity_kind']
        metadata = {key: a['original'][key] for key in ('role', 'subject_id', 'basis')}
        if result_kind and a['quantity_kind'] and result_kind != a['quantity_kind']:
            raise MeasurementError('Addition cannot change quantity meaning')
    result = normalize_measurement({'value': _number(value.magnitude), 'unit': str(value.units),
                                    'quantity_kind': inferred, **metadata}, target_unit)
    result['calculation'] = {'operation': operation, 'operands': [a, b],
                             'status': 'dimensional_calculation_not_validated_production_estimate'}
    return result


def normalize_spec_candidate(candidate: dict, *, field: str, subject_id: str, source: str) -> dict:
    """Nonblocking adapter for the existing brochure extractor; retain gaps."""
    supplied_value = candidate.get('value')
    if isinstance(supplied_value, str) and re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?', supplied_value):
        supplied_value = supplied_value.replace(',', '')
    record = {'value': supplied_value, 'unit': candidate.get('unit'),
              'role': field, 'subject_id': subject_id,
              'source': {'reference': source, 'text_line': candidate.get('text_line'),
                         'context': candidate.get('context'), 'attribution': 'document_candidate_unverified'}}
    try:
        return normalize_measurement(record)
    except (ValueError, TypeError) as exc:
        return {'status': 'unresolved', 'original': record, 'reason': str(exc)}
