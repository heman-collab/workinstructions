"""Save deterministic numerical controls and replay previously captured live discovery.

No network or local model is called by this script. The real-BOM replay is labelled
separately from the recorded live test and the explicitly synthetic control.
"""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from manufacturing_systems_engineer import ManufacturingSystemsEngineer
from flowline_contract import fingerprint
from route_state_planner import key
from run_busbar_flowline_test import make_report


def write(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')


def main():
    fixture_path=ROOT/'tests/test_manufacturing_systems_engineer.py'
    spec=importlib.util.spec_from_file_location('numerical_control_fixture',fixture_path)
    fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
    document=fixture.fixture()
    operations=[fixture.operation('stage-'+str(i), ['stage-'+str(i-1)] if i>1 else []) for i in range(1,5)]
    states=['stock','state1','state2','state3','product']
    planner=document['planner_input']
    planner['operations']=operations
    planner['states']=[fixture.state(s,s=='stock') for s in states]
    planner['operation_flows']=[dict(**{k:op[k] for k in ('part_id','route_id','operation_id')},
        inputs=[states[i]],outputs=[states[i+1]],kind='transform',provenance={'basis':'synthetic numerical control'})
        for i,op in enumerate(operations)]
    planner['final_demands']=[dict(state_id='product',quantity=fixture.q(.72))]
    document['operation_contracts']=[fixture.contract(op,states[i],states[i+1]) for i,op in enumerate(operations)]
    document['batch_id']='synthetic-four-operation-numerical-control'
    write(ROOT/'examples/flowline_numerical_control.json',document)
    control=ManufacturingSystemsEngineer(ROOT/'outputs/flowline-validation/numerical-control').run(document)
    selected=control['scenarios'][0]
    assert all(e['material_execution_status']=='simulated' for e in selected['operations'].values())
    assert all(e['port_material_balance']['status']=='passed' for e in selected['operations'].values())
    assert selected['final_output'][0]['delivered'] is not None
    assert selected['aggregates']['batch']['energy']['status']=='calculated_subtotal'
    control_report=dict(basis='Synthetic four-operation test. Constants are test inputs, NOT busbar production estimates.',
        operations=len(selected['operations']), final_output=selected['final_output'],
        raw_material_demand=selected['raw_material_demand'],batch_totals=selected['aggregates']['batch'],
        backward_demand='resolved',forward_mapped_mass_closure='passed_for_every_operation',
        energy_accounting='calculated_once_per_physical_stream',status=control['status'],
        limitations=selected['unresolved'])
    write(ROOT/'outputs/flowline-validation/numerical_control_report.json',control_report)

    live_path=ROOT/'outputs/copper-busbar-flowline/flowline_result.json'
    live=json.loads(live_path.read_text(encoding='utf-8'))
    source=json.loads((ROOT/'examples/copper_busbar_flowline.json').read_text(encoding='utf-8'))
    # Complete the inventory mapping without supplying a fabricated zero.
    for op in source['operation_contracts']:
        if not any(c['category']=='accumulation' for c in op['request']['result_contract']):
            op['request']['result_contract'].append(dict(id='accumulation',category='accumulation',
                meaning='Material remaining within the operation boundary',binding='@material.accumulation_mass',
                unit='kg',quantity_basis='total_for_selection',stream_id=op['operation_id']+':accumulation'))
    write(ROOT/'examples/copper_busbar_flowline.json',source)
    receipts=live['scenarios'][0]['discovery']
    class RecordedDiscovery:
        folder=live_path.parent/'discovery'
        def family(self,operation,family):
            original=receipts.get(key(operation),{})
            for row in original.get('families',[]):
                if row.get('equipment_family',{}).get('name')==family['name']:
                    result=deepcopy(row)
                    result['replay_provenance']=dict(live_result=str(live_path),input_hash=live['source_sha256'])
                    return result
            return dict(status='unresolved',candidates=[],attempts=[],gaps=['No recorded live result for this family'])
    replay=ManufacturingSystemsEngineer(ROOT/'outputs/flowline-validation/busbar-replay',
        discovery=RecordedDiscovery(),max_families=1).run(source)
    replay['test_run']=dict(mode='offline_replay_of_recorded_live_discovery',live_source=str(live_path),
        live_duration_seconds=live['test_run']['elapsed_seconds'],
        disclosure='Discovery attempts/evidence are replayed; no fresh network or model call occurred. Final coordinator code re-executed.',
        program_hash_basis='SHA-256 of raw file bytes',
        program_hashes={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in
            ('manufacturing_systems_engineer.py','route_state_planner.py','universal_operation_agent.py','flowline_contract.py','engineering_calculation_engine.py')})
    report=make_report(replay,[o['operation_id'] for o in source['planner_input']['process_engineering']['operations']])
    report['test_run']=replay['test_run']
    write(ROOT/'outputs/flowline-validation/busbar_replay_report.json',report)
    write(ROOT/'outputs/flowline-validation/busbar-replay/flowline_result.json',replay)
    print(json.dumps(dict(control_operations=4,control_mass_closure='passed',control_energy=selected['aggregates']['batch']['energy'],
        busbar_status=replay['status'],busbar_dispatched=report['scenarios'][0]['operations_dispatched'])))


if __name__=='__main__':main()
