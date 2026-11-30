"""Explicit incoming-stock scenarios, not manufacturing routes or feasibility.

Only source-backed feature declarations establish existing/absent features.
Cylindrical stock dimensions provide a limited nominal size comparison; they do
not establish containment, allowances, material suitability or a process.
"""
from copy import deepcopy
from typing import Literal

from pydantic import Field, model_validator
from routing_requirements import ContractModel, Evidence, build_requirements

VERSION = 'stonair-stock-state-1'


class Size(ContractModel):
    value: float
    unit: str = Field(min_length=1)

    @model_validator(mode='before')
    @classmethod
    def numeric(cls, data):
        if isinstance(data, dict) and (isinstance(data.get('value'), bool) or not isinstance(data.get('value'), (int, float))):
            raise ValueError('Stock dimensions must be numeric')
        return data


class FeatureState(ContractModel):
    feature_id: str = Field(min_length=1)
    state: Literal['present_to_target', 'absent', 'unknown']
    reference: str = Field(min_length=1)


class StockScenario(ContractModel):
    scenario_id: str = Field(min_length=1)
    status: Literal['declared', 'proposed']
    form: Literal['bar', 'tube', 'plate', 'billet', 'preform', 'purchased_finished', 'unknown']
    make_buy: Literal['make', 'buy', 'unknown'] = 'unknown'
    basis: str = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)
    material: str | None = Field(default=None, min_length=1)
    # Explicit cross-section avoids assuming all bars are round.
    cross_section: Literal['round', 'rectangular', 'unknown'] = 'unknown'
    diameter: Size | None = None
    length: Size | None = None
    width: Size | None = None
    height: Size | None = None
    feature_states: list[FeatureState] = Field(default_factory=list)
    target_conformity_reference: str | None = Field(default=None, min_length=1)

    @model_validator(mode='after')
    def coherent(self):
        ids = [s.feature_id for s in self.feature_states]
        if len(ids) != len(set(ids)):
            raise ValueError('Duplicate incoming feature state')
        if self.diameter is not None and self.cross_section != 'round':
            raise ValueError('Diameter comparison requires explicitly round stock')
        if self.form == 'purchased_finished' and self.make_buy == 'make':
            raise ValueError('Purchased finished stock contradicts make')
        if self.target_conformity_reference and self.form != 'purchased_finished':
            raise ValueError('Whole-part conformity declaration is only supported for purchased finished stock')
        if self.target_conformity_reference and any(s.state == 'absent' for s in self.feature_states):
            raise ValueError('Whole-part conformity contradicts an absent feature')
        return self


def plan_stock_state(adapted_part: dict, scenarios: list[dict] | None = None) -> dict:
    """Evaluate independent user/engineering scenarios. Never select one silently.

    Step 03 requirements_input is revalidated. Omitted scenarios produce an
    unresolved state plus labeled form suggestions without assumed sizes.
    Every source feature gets an outcome, including unresolved geometry.
    """
    pid = adapted_part['definition_id']
    contract = build_requirements(adapted_part['requirements_input'])
    if contract['part_id'] != pid:
        raise ValueError('Requirements belong to a different CAD definition')
    features = adapted_part['features']
    by_id = {f['id']: f for f in features}
    if len(by_id) != len(features) or set(by_id) != set(contract['feature_ids']):
        raise ValueError('Feature IDs and requirements ownership disagree')
    if any(f['owner_definition_id'] != pid for f in features):
        raise ValueError('Feature belongs to another definition')
    resolved = {(r['owner_id'], r['property']): r['value'] for r in contract['requirements']
                if r['status'] == 'resolved' and r['quantity_kind'] == 'length' and r['unit'] == 'mm'}
    uncertain = {r['owner_id'] for r in contract['requirements'] if r['status'] != 'resolved'}
    parsed = [StockScenario.model_validate(s) for s in scenarios or []]
    if len({s.scenario_id for s in parsed}) != len(parsed):
        raise ValueError('Duplicate scenario IDs')
    plans = []
    for s in parsed:
        states = {x.feature_id: x for x in s.feature_states}
        if set(states) - set(by_id):
            raise ValueError('Incoming stock feature declaration references an unknown feature')
        dims = {}
        for name in ('diameter', 'length', 'width', 'height'):
            value = getattr(s, name)
            if value is not None:
                check = build_requirements(dict(part_id=pid, observations=[dict(
                    observation_id='stock-'+name, owner_id=pid, property=name,
                    quantity_kind='length', value=value.value, unit=value.unit,
                    status='declared', evidence=[e.model_dump() for e in s.evidence])]))
                dims[name] = check['requirements'][0]['value']
        questions = []
        if s.status == 'proposed': questions.append('Confirm this proposed stock scenario before use')
        if s.form == 'unknown': questions.append('Declare incoming stock form')
        if s.make_buy == 'unknown': questions.append('Declare make/buy intent')
        if s.material is None: questions.append('Declare incoming stock material and grade')
        outcomes = []
        for f in features:
            fid = f['id']
            outcome = dict(feature_id=fid, kind=f['kind'], state='unknown',
                           required_change=None, reference=None, issues=[])
            state = states.get(fid)
            if f['status'] != 'adapted' or fid in uncertain:
                outcome['issues'].append('Target geometry is unresolved; stock declaration cannot resolve it')
            elif state and state.state != 'unknown':
                outcome.update(state='already_present' if state.state == 'present_to_target' else 'transformation_required',
                               required_change=None if state.state == 'present_to_target' else 'create_target_geometry', reference=state.reference)
            elif s.target_conformity_reference and not state:
                outcome.update(state='already_present', reference=s.target_conformity_reference)
            elif f['kind'] == 'external_cylinder' and s.form == 'bar' and s.cross_section == 'round' and not state:
                target_d = resolved.get((fid, 'diameter_mm'))
                target_l = resolved.get((fid, 'axial_extent_mm'))
                # Comparing one feature to a whole bar is only justified for a
                # single cylinder target; compound parts need stock containment.
                if len(features) == 1 and target_d is not None and target_l is not None and {'diameter','length'} <= dims.keys():
                    outcome['nominal_size_comparison'] = dict(stock_diameter_mm=dims['diameter'], stock_length_mm=dims['length'],
                                                               target_diameter_mm=target_d, target_length_mm=target_l)
                    if dims['diameter'] < target_d - 1e-9 or dims['length'] < target_l - 1e-9:
                        outcome.update(state='incompatible_nominal_size', required_change=None)
                        outcome['issues'].append('Round bar is smaller than the target cylinder in this nominal comparison')
                    elif dims['diameter'] > target_d + 1e-9 or dims['length'] > target_l + 1e-9:
                        outcome.update(state='transformation_required', required_change='reduce_nominal_cylinder_envelope')
                        outcome['issues'].append('Containment, machining allowance, finish and tolerance still require validation')
                    else:
                        outcome['issues'].append('Equal nominal dimensions do not establish target finish or tolerance')
                else:
                    outcome['issues'].append('Nominal comparison requires one cylinder, its target dimensions and stock diameter/length')
            if s.status == 'proposed':
                outcome['conditional_on_stock_confirmation'] = True
            outcomes.append(outcome)
        if not features: questions.append('No interpreted target features; coverage is not established')
        if any(o['state'] == 'unknown' for o in outcomes): questions.append('Declare which target features already exist in stock')
        if any(o['state'] == 'incompatible_nominal_size' for o in outcomes):
            status = 'incompatible_nominal_size'
        elif questions: status = 'unresolved'
        else: status = 'declared_feature_accounting'
        plans.append(dict(scenario=s.model_dump(mode='json'), normalized_stock_dimensions_mm=dims,
                          status=status, feature_states=outcomes, questions=questions,
                          manufacturing_feasibility='not_assessed', material_compatibility='not_assessed'))
    suggestions = []
    if not parsed:
        kinds = {f['kind'] for f in features if f['status'] == 'adapted'}
        if 'external_cylinder' in kinds: suggestions.append('bar')
        if 'rectangular_channel' in kinds: suggestions.append('tube')
        suggestions.extend(['preform', 'purchased_finished'])
    return dict(schema_version=VERSION, definition_id=pid,
                status='scenarios_available' if plans else 'stock_undeclared', scenarios=plans,
                form_suggestions=[dict(form=x, status='proposed', basis='Alternative to review, not an inferred incoming state') for x in suggestions],
                target_features=deepcopy(features),
                questions=[] if plans else ['Declare stock, make/buy intent, material and existing features'],
                selected_scenario_id=None, manufacturing_processes=[])
