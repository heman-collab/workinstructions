"""Cold-process artifact lifecycle: explicit owner loads, then no redispatch."""
from pathlib import Path
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend')]
from work_instruction import assembly_joint_rules as joining
from work_instruction import subassembly_planner as units, geometry_actions as geometry, base_selection as base
from work_instruction import assembly_loop as compiler, assembly_action_plan as catalogue
from work_instruction import support_prerequisite_bridge as bridge, assembly_precedence as prerequisites, assembly_state as state

def read(slug,kind): return (ROOT/f'examples/work_instruction/{slug}-{kind}.v1.json').read_text(encoding='utf-8')
loaded=set()
def joining_load(raw):
    key=json.dumps(raw,sort_keys=True)
    if key not in loaded:
        joining.reload_validation(json.dumps(raw),joining.ValidationRequest.model_validate(raw['request']))
        loaded.add(key)

compiler_raw=json.loads(read('subassembly-action-compiler','request'))
catalogue_raw=json.loads(read('assembly-action-catalogue','request'))
base_raw=json.loads(read('base-prerequisite-handoff','request'))
joining_load(compiler_raw['units']['request']['joining']['validation'])
joining_load(catalogue_raw['joining']['validation'])
joining_load(base_raw['selection']['request']['support']['request']['inventory']['request']['inputs']['request']['joining']['validation'])
u=compiler_raw['units']; units.reload_subassemblies(json.dumps(u),units.SubassemblyRequest.model_validate(u['request']))
g=catalogue_raw['geometry']; geometry.reload_geometry_actions(json.dumps(g),geometry.GeometryRequest.model_validate(g['request']))
b=base_raw['selection']; base.reload_selection(json.dumps(b),base.SelectionRequest.model_validate(b['request']))
request=catalogue.CatalogueRequest.model_validate(catalogue_raw)
catalogue.reload_catalogue(read('assembly-action-catalogue','result'),request)

def forbidden(*args,**kwargs): raise AssertionError('Downstream owner redispatch forbidden')
for module in (joining,units,geometry,base,base.physics): module._derive=forbidden
entries=(('subassembly-action-compiler',compiler.CompilerRequest,compiler.CompilerResult),
         ('assembly-action-catalogue',catalogue.CatalogueRequest,catalogue.CanonicalPlan),
         ('base-prerequisite-handoff',bridge.HandoffRequest,bridge.HandoffResult),
         ('prerequisite-constraints',prerequisites.ConstraintRequest,prerequisites.ConstraintResult),
         ('assembly-state-transitions',state.TransitionPacket,state.StateJournal))
for slug,request_type,result_type in entries:
    request_type.model_validate_json(read(slug,'request'))
    result_type.model_validate_json(read(slug,'result'))
    print(slug+': cold saved request/result verified without downstream physical-owner dispatch',flush=True)
print('All ten saved examples passed cold-process verification',flush=True)
