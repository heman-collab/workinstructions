"""Versioned CAD/BOM requirements contract; no routing or source-priority policy.

Call build_requirements with a part_id, optional revision and observations.
Each observation names an owner (part or feature ID), property, quantity kind,
value/unit, evidence status and source references. Reconciliation compares only
the same owner/property. Missing observations imply nothing about completeness.
"""
from __future__ import annotations

from itertools import combinations
from math import isclose, isfinite
from pathlib import Path
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

sys.path.insert(0, str(Path(__file__).resolve().parent / 'backend'))
from app.core.measurements import normalize_measurement

VERSION = 'stonair-routing-requirements-1'
UNITS = {'length': 'mm', 'mass': 'kg', 'count': 'piece',
         'angle': 'degree', 'area': 'mm**2', 'volume': 'mm**3',
         'density': 'kg/m**3'}


class ContractModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False,
                              str_strip_whitespace=True)


class Evidence(ContractModel):
    source: Literal['bom', 'cad', 'engineering', 'inference']
    reference: str = Field(min_length=1)
    locator: str | None = Field(default=None, min_length=1)


class Observation(ContractModel):
    observation_id: str = Field(min_length=1)
    owner_id: str = Field(min_length=1)
    property: str = Field(min_length=1)
    quantity_kind: Literal['text', 'length', 'mass', 'count', 'angle',
                           'area', 'volume', 'density']
    value: float | str | None = None
    unit: str | None = None
    status: Literal['measured', 'declared', 'inferred', 'unresolved']
    evidence: list[Evidence] = Field(min_length=1)
    basis: str | None = Field(default=None, min_length=1)

    @field_validator('value', mode='before')
    @classmethod
    def check_scalar(cls, value):
        if value is not None and (isinstance(value, bool) or
                                  not isinstance(value, (str, int, float))):
            raise ValueError('value must be text, a finite number or null')
        return value

    @model_validator(mode='after')
    def check_semantics(self):
        if self.status == 'unresolved':
            if self.value is not None or not self.basis:
                raise ValueError('unresolved requires null value and an explanation in basis')
        elif self.value is None:
            raise ValueError('known observations require a value')
        if self.status == 'inferred' and not self.basis:
            raise ValueError('inferred observations require an explicit basis')
        if self.quantity_kind == 'text':
            if self.unit is not None:
                raise ValueError('text must not have a unit')
            if self.value is not None and (not isinstance(self.value, str) or not self.value.strip()):
                raise ValueError('text requires a nonempty string')
        else:
            if not self.unit:
                raise ValueError('physical quantities require an explicit unit')
            if self.value is not None and (not isinstance(self.value, (int, float)) or not isfinite(self.value)):
                raise ValueError('physical values must be finite numbers, not numeric strings')
            # Validate units even when the quantity is unknown; the probe is not output.
            normalized = normalize_measurement(
                {'value': self.value if self.value is not None else 1,
                 'unit': self.unit, 'quantity_kind': self.quantity_kind},
                UNITS[self.quantity_kind])
            if self.value is not None:
                n = normalized['value']
                if n < 0 or (self.quantity_kind != 'angle' and n == 0):
                    raise ValueError('physical size/mass/count must be positive; angle may be zero')
                if self.quantity_kind == 'count' and not float(n).is_integer():
                    raise ValueError('part count must be an integer')
        return self


class PartRequirements(ContractModel):
    schema_version: Literal['stonair-routing-requirements-1'] = VERSION
    part_id: str = Field(min_length=1)
    revision: str | None = Field(default=None, min_length=1)
    feature_ids: list[str] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)

    @model_validator(mode='after')
    def check_identity(self):
        if any(not f.strip() or f != f.strip() for f in self.feature_ids):
            raise ValueError('feature IDs must be nonempty and trimmed')
        if len(set(self.feature_ids)) != len(self.feature_ids) or self.part_id in self.feature_ids:
            raise ValueError('part and feature IDs must be distinct')
        ids = [o.observation_id for o in self.observations]
        if len(set(ids)) != len(ids):
            raise ValueError('observation IDs must be unique')
        owners = {self.part_id, *self.feature_ids}
        if any(o.owner_id not in owners for o in self.observations):
            raise ValueError('observation owner must be this part or one of its features')
        return self


def build_requirements(payload: dict) -> dict:
    """Validate and reconcile observations without mutating input or choosing a source.

    Numeric equality allows only conversion roundoff (relative 1e-12, absolute
    1e-12 in canonical units), not a manufacturing tolerance. Text comparison is
    exact after whitespace trimming; material aliases/grades are not guessed.
    Inferred values remain provisional even when they agree with another source.
    """
    part = PartRequirements.model_validate(payload)
    groups = {}
    for observation in part.observations:
        record = observation.model_dump(mode='json')
        value = observation.value
        if value is not None and observation.quantity_kind != 'text':
            value = normalize_measurement(
                {'value': value, 'unit': observation.unit,
                 'quantity_kind': observation.quantity_kind},
                UNITS[observation.quantity_kind])['value']
        record['normalized_value'] = value
        record['normalized_unit'] = UNITS.get(observation.quantity_kind)
        groups.setdefault((observation.owner_id, observation.property), []).append(record)

    requirements = []
    for (owner, name), records in groups.items():
        known = [r for r in records if r['normalized_value'] is not None]
        kinds = {r['quantity_kind'] for r in records}
        conflicts = []
        for a, b in combinations(known, 2):
            x, y = a['normalized_value'], b['normalized_value']
            equal = a['quantity_kind'] == b['quantity_kind'] and (
                x == y if isinstance(x, str) or isinstance(y, str)
                else isclose(x, y, rel_tol=1e-12, abs_tol=1e-12))
            if not equal:
                conflicts.append([a['observation_id'], b['observation_id']])
        if conflicts or len(kinds) != 1:
            status = 'conflict'
        elif any(r['status'] == 'unresolved' for r in records):
            status = 'unresolved'
        elif any(r['status'] == 'inferred' for r in records):
            status = 'provisional'
        else:
            status = 'resolved'
        requirements.append({'owner_id': owner, 'property': name, 'status': status,
                             'value': known[0]['normalized_value'] if status == 'resolved' else None,
                             'unit': UNITS.get(records[0]['quantity_kind']) if len(kinds) == 1 else None,
                             'quantity_kind': next(iter(kinds)) if len(kinds) == 1 else None,
                             'conflicting_observation_pairs': conflicts,
                             'kind_conflict': len(kinds) != 1, 'observations': records})
    return {'schema_version': VERSION, 'part_id': part.part_id, 'revision': part.revision,
            'feature_ids': part.feature_ids, 'requirements': requirements,
            'completeness': 'not_assessed'}
