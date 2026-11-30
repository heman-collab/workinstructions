"""Native owner wiring for source-to-instruction runs.

Inputs are data, never imported Python or receipt generators. All engineering
results are produced by their existing owner. Missing required inputs remain
explicit and cannot be replaced by the manual recipe path.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import importlib
import inspect
import json
import os
from pathlib import Path
from typing import get_args

from pydantic import BaseModel, ValidationError
from .assembly_contracts import AssemblyJoint, ContractContext, InstructionRequest, RecordReference, SettingsDependency, SourceBinding, SourceRecord, VersionedRecord
from .contract_core import canonical_json_bytes
from . import planning_settings
from .step_runtime import prepare_step


@dataclass(frozen=True)
class Owner:
    id: str
    module: str
    method: str
    request: str | None
    dependencies: tuple[str,...] = ()
    # Exact constructor/runtime inputs; this is not heuristic matching by name.
    defaults: tuple[tuple[str,str],...] = ()
    arguments: tuple[tuple[str,str],...] = ()


OWNERS = (
 Owner('cad_task_mates','cad_mating_analysis','build_mating_analysis','MatingRequest',('cad_task_features','cad_metadata'),
       (('features','cad_task_features.result'),('metadata','cad_metadata.result')), (('feature_package','cad_task_features'),('metadata_package','cad_metadata'))),
 Owner('cad_task_fasteners','cad_fastener_recognition','identify_fasteners','FastenerRequest',('cad_task_features','cad_metadata'),
       (('features','cad_task_features.result'),('metadata','cad_metadata.result')), (('feature_package','cad_task_features'),('metadata_package','cad_metadata'))),
 Owner('cad_task_properties','cad_physical_properties','build_physical_properties','PropertyRequest',('cad_task_features','cad_metadata'),
       (('features','cad_task_features.result'),('metadata','cad_metadata.result')), (('feature_package','cad_task_features'),('metadata_package','cad_metadata'))),
 Owner('cad_task_fastener_locations','cad_fastener_locations','locate_fasteners','LocationRequest',('cad_task_fasteners','cad_task_mates'),
       (('identification','cad_task_fasteners.result'),('mating','cad_task_mates.result')), (('identification_package','cad_task_fasteners'),('mating_package','cad_task_mates'))),
 Owner('plan_matcher','work_instruction.cad_bom_matcher','build_matching','MatchingRequest',('cad_structure','parse'),
       (('structure','cad_structure.result'),('metadata','cad_metadata.result'),('bom','parse')), (('structured','cad_structure'),('metadata_package','cad_metadata'),('bom_originals','bom_originals'))),
 Owner('wi_scene','work_instruction.assembly_scene_adapter','build_scene','SceneRequest',('plan_matcher','cad_coverage'),
       (('catalog','cad_task_parts.result'),('matching','plan_matcher.result'),('coverage','cad_coverage.result'),('sources','sources'),('placements','placements'))),
 Owner('ops_context','operation_context','normalize_operations','OperationContextRequest'),
 Owner('workplace_context','workplace_context','normalize_workplace_context','WorkplaceContextRequest'),
 Owner('handling_context','handling_fixture_context','normalize_handling_context','HandlingContextRequest',('ops_context','workplace_context'),
       (('operations','ops_context'),('workplace','workplace_context'),('evidence','workplace_context'))),
 Owner('safety_sources','safety_rule_registry','resolve_rule_registry','RegistryRequest'),
 Owner('cad_osha','osha_safety_bridge','evaluate_safety','SafetyRequest',('ops_context','workplace_context','safety_sources'),
       (('operations','ops_context'),('workplace','workplace_context'),('registry','safety_sources'))),
 Owner('wi_interfaces','work_instruction.assembly_interfaces','query_connections','ConnectionRequest',('wi_scene',),
       (('scene','wi_scene.result'),('mating','cad_task_mates.result'),('identification','cad_task_fasteners.result'),('locations','cad_task_fastener_locations.result'))),
 Owner('wi_proposals','work_instruction.assembly_joining_proposals','propose_joining','JoiningRequest',('wi_interfaces','parse'),
       (('connections','wi_interfaces'),('bom','parse'))),
 Owner('joining_calculations','joining_engineering_calculations','calculate_joining','CalculationRequest',('wi_interfaces',),
       (('connections','wi_interfaces'),('proposals','wi_proposals'))),
 Owner('joining_tooling','joining_tooling_requirements','suggest_tools','ToolingRequest',('wi_interfaces',),
       (('connections','wi_interfaces'),)),
 Owner('wi_joint_rules','work_instruction.assembly_joint_rules','validate_joining','ValidationRequest',('wi_interfaces',),
       (('connections','wi_interfaces'),)),
 Owner('wi_reviewed_joining','work_instruction.reviewed_joining_bridge','prepare_joining_handoff','JoiningHandoffRequest',('wi_joint_rules',),
       (('validation_request','wi_joint_rules.request'),)),
 Owner('wi_support_bridge','work_instruction.joining_support_bridge','prepare_base_inputs','BaseInputRequest',('wi_scene','wi_reviewed_joining'),
       (('scene','wi_scene.result'),('joining','wi_reviewed_joining'),('properties','cad_task_properties.result'),('handling','handling_context'),('workplace','workplace_context'))),
 Owner('wi_structural','work_instruction.structural_base_planner','generate_base_candidates','CandidateRequest',('wi_support_bridge',),
       (('inputs','wi_support_bridge'),)),
 Owner('wi_base','work_instruction.base_support_planner','evaluate_support','SupportRequest',('wi_structural',),
       (('inventory','wi_structural'),)),
 Owner('wi_selection','work_instruction.base_selection','select_base','SelectionRequest',('wi_base',),
       (('support','wi_base'),)),
 Owner('wi_independent','work_instruction.subassembly_planner','plan_subassemblies','SubassemblyRequest',('wi_scene','wi_interfaces','wi_reviewed_joining'),
       (('scene','wi_scene.result'),('connections','wi_interfaces'),('joining','wi_reviewed_joining'))),
 Owner('wi_geometry_actions','work_instruction.geometry_actions','generate_geometry_actions','GeometryRequest',('wi_interfaces',),
       (('connections','wi_interfaces'),)),
 Owner('wi_loop','work_instruction.assembly_loop','compile_subassemblies','CompilerRequest',('wi_independent',),(('units','wi_independent'),)),
 Owner('wi_action_plan','work_instruction.assembly_action_plan','build_catalogue','CatalogueRequest',('wi_scene','wi_geometry_actions','wi_reviewed_joining'),
       (('model','wi_scene.result.model'),('geometry','wi_geometry_actions'),('joining','wi_reviewed_joining'),('compilation','wi_loop'),('selected_base','wi_selection'))),
 Owner('wi_prereq_bridge','work_instruction.support_prerequisite_bridge','handoff_prerequisites','HandoffRequest',('wi_selection','wi_action_plan'),(('plan','wi_action_plan'),('selection','wi_selection'))),
 Owner('wi_precedence','work_instruction.assembly_precedence','normalize_plan',None,('wi_action_plan',),arguments=(('plan','wi_action_plan'),)),
 Owner('wi_state','work_instruction.assembly_state','new_journal',None,('wi_action_plan','wi_precedence'),arguments=(('plan','wi_action_plan'),('constraints','wi_precedence'))),
 Owner('wi_start','work_instruction.start_position_planner','generate_starts','StartRequest',('wi_state',)),
 Owner('wi_motion','work_instruction.assembly_motion_validator','evaluate_motion','EngineRequest'),
 Owner('wi_state_motion','work_instruction.state_motion_bridge','check_installation','InstallationRequest'),
 Owner('wi_state_support','work_instruction.state_support_bridge','check_support','SupportRequest'),
 Owner('wi_attach','work_instruction.state_attachment_motion','check_mounting','MountingRequest'),
 Owner('wi_action_motion','work_instruction.action_motion_bridge','study_motion','StudyRequest'),
 Owner('wi_auto','work_instruction.cad_sequence_proposal','propose_sequence','ProposalRequest',('wi_scene','wi_interfaces'),
       (('model','wi_scene.result.model'),)),
 Owner('wi_execution','work_instruction.state_execution_checks','check_state_execution','CheckExecutionRequest'),
 Owner('wi_search_bridge','work_instruction.cad_sequence_bridge','run_search','SearchInput',('wi_state',),(('journal','wi_state'),('scene','wi_action_plan.scene'),('connections','wi_action_plan.connections'))),
 Owner('wi_native','work_instruction.native_validation_evidence','verify_evidence','VerificationRequest'),
 Owner('wi_review','work_instruction.assembly_plan_validation','validate_plan','PlanCoverageRequest',('wi_search_bridge',),
       (('journal','selected_journal'),('candidate','search_outcome.incumbent'),('goals','requests.wi_search_bridge.goals'),('evidence','verified_evidence'))),
 Owner('wi_output','work_instruction.cad_instruction_output','prepare_content','ContentRequest',('wi_review',),
       (('coverage','wi_review'),('inputs','wi_action_plan.catalogue.model.inputs'),('attempts','search_outcome.snapshot.attempts'))),
 Owner('wi_adapter','work_instruction.assembly_recipe_adapter','convert_recipe','RecipeRequest',('wi_output',),(('content','wi_output'),)),
 Owner('wi_illustrations','work_instruction.cad_instruction_illustrations','build_illustrations','IllustrationBuildRequest',('wi_adapter',),(('recipe','wi_adapter'),)),
 Owner('wi_generate','work_instruction.generate','render_instructions','RenderRequest',('wi_adapter','wi_illustrations'),
       (('handoff','wi_adapter.handoff'),('conversion','wi_adapter'),('declarations','wi_output.request.declarations'),
        ('future_requirements','wi_review.future_obligations'),('future_constraints','wi_review.future_constraints'),
        ('manifest','wi_illustrations.manifest'),('images','wi_illustrations.images'),('illustration_result','wi_illustrations'),
        ('asset_declarations','wi_illustrations.request.assets'))),
)
BY_ID={owner.id:owner for owner in OWNERS}
SOURCE_OWNERS=('cad_intake_validation','cad_native_adapter','cad_structure','cad_metadata','cad_task_parts','cad_task_features','cad_coverage')


class MissingInput(ValueError):
    pass


def serializable(value):
    if isinstance(value,BaseModel):return value.model_dump(mode='json')
    if isinstance(value,(tuple,list)):return [serializable(x) for x in value]
    if hasattr(value,'result'):return serializable(value.result)
    if isinstance(value,dict):return {str(k):serializable(v) for k,v in value.items()}
    if value is None or isinstance(value,(str,int,float,bool)):return value
    raise TypeError('Runtime-only object cannot be serialized as an owner result: '+type(value).__name__)


def public_path(root, path):
    value=root
    for segment in path.split('.'):
        if not segment or segment.startswith('_'):raise ValueError('Only public data paths are allowed')
        if isinstance(value,dict):value=value[segment]
        elif isinstance(value,(list,tuple)):value=value[int(segment)]
        elif isinstance(value,BaseModel) and segment in type(value).model_fields:value=getattr(value,segment)
        elif hasattr(type(value),'__dataclass_fields__') and segment in type(value).__dataclass_fields__:value=getattr(value,segment)
        else:raise ValueError('Reference is not a declared data field: '+path)
    return value


class NativeRun:
    def __init__(self,source,directory,inputs=None,*,interpretation=None,progress=None,await_answers=None):
        self.source=Path(source).resolve();self.directory=Path(directory).resolve()
        self.inputs={} if inputs is None else inputs
        if not isinstance(self.inputs,dict):raise ValueError('Workflow inputs must be an object')
        if set(self.inputs)-{'schema_version','owners','bom','settings','search','specialists','title','review','evidence','requirements','welding','joining_drafts','recipe','base_retry','planning_feedback','diagnostic_mapping','state_checkpoint','search_checkpoint','prerequisite_handoffs'}:
            raise ValueError('Unknown workflow input section')
        if self.inputs.get('schema_version','native-workflow-inputs/1')!='native-workflow-inputs/1':raise ValueError('Unsupported workflow inputs version')
        for section in ('owners','bom','settings','search','specialists','review'):
            if section in self.inputs and not isinstance(self.inputs[section],dict):raise ValueError(section+' must be an object')
        if set(self.inputs.get('owners',{}))-BY_ID.keys():raise ValueError('Unknown owner ID in supplied inputs')
        if 'state_checkpoint' in self.inputs and (not isinstance(self.inputs['state_checkpoint'],str) or not self.inputs['state_checkpoint'].strip()):
            raise ValueError('State checkpoint must name an existing run-local journal')
        if 'welding' in self.inputs:
            if not isinstance(self.inputs['welding'], dict):raise ValueError('welding must be an object')
            if 'specifications' in self.inputs.get('owners',{}).get('wi_joint_rules',{}).get('request',{}):
                raise ValueError('Supply welding input or explicit specifications, not both')
        if 'joining_drafts' in self.inputs:
            from .joining_draft_bridge import DraftJoiningInput
            DraftJoiningInput.model_validate(self.inputs['joining_drafts'])
            if 'welding' in self.inputs or 'specifications' in self.inputs.get('owners',{}).get('wi_joint_rules',{}).get('request',{}):
                raise ValueError('Choose draft proposal scopes or explicit joining specifications')
        if 'requirements' in self.inputs and (not isinstance(self.inputs['requirements'],list) or any(not isinstance(r,dict) for r in self.inputs['requirements'])):
            raise ValueError('requirements must be an array of source-bound requirement requests')
        if 'base_retry' in self.inputs and (not isinstance(self.inputs['base_retry'],dict)
                or set(self.inputs['base_retry'])!={'selection','attempt'}):
            raise ValueError('Base retry requires exact selection and attempt references')
        if 'planning_feedback' in self.inputs:
            from .planning_feedback_bridge import SOURCES
            routes=self.inputs['planning_feedback']
            if not isinstance(routes,dict) or set(routes)-SOURCES.keys():raise ValueError('Unknown planning feedback target')
            for target,items in routes.items():
                if not isinstance(items,(list,tuple)):raise ValueError('Planning feedback must be an array')
                for item in items:
                    if (not isinstance(item,dict) or not {'source_owner','source','target'}<=set(item)
                            or set(item)-{'source_owner','source','target','native'} or item['source_owner'] not in SOURCES[target]):
                        raise ValueError('Invalid planning feedback route')
        self.progress=progress or (lambda stage:None)
        self.await_answers=await_answers
        self.products={'requests':{}};self.stages=[];self.interpretation=interpretation
        self.run_id=self.directory.name
        self.execution_requests={};self.original_payloads={}
        self.execution_results={}
        self.used_candidate_retries=set()
        self.feedback_reports={}
        self.original_paths={};self.original_motions={}
        self.attempted=set();self.planning_model=None
        self.declared_evidence=tuple(RecordReference.model_validate(r) for r in self.inputs.get('evidence',()))
        if len({r.record_id for r in self.declared_evidence})!=len(self.declared_evidence):raise ValueError('Duplicate declared evidence identities')
        # Resolve with the existing owner during preflight, before capture/queueing.
        self.settings_snapshot=planning_settings.resolve_settings(planning_settings.SettingsRequest.model_validate(self.inputs.get('settings',
            {'consumers':[{'consumer_id':key} for key in get_args(planning_settings.ConsumerId)]})))
        self.directory.mkdir(parents=True,exist_ok=True)

    def ensure(self, identity):
        """Resolve declared native handoffs on demand from coordinator calls."""
        if identity=='cad_coverage':
            self.refresh_coverage()
            return
        if identity in self.products or identity in self.attempted:return
        owner=BY_ID.get(identity)
        if owner is None:return
        self.attempted.add(identity)
        # Optional package inputs are attempted too, but absence is retained by
        # the native request schema, never filled with inferred engineering.
        parents=tuple(dict.fromkeys((*owner.dependencies,
            *(p.split('.')[0] for _,p in (*owner.defaults,*owner.arguments)))))
        extra={'wi_interfaces':('cad_task_mates','cad_task_fasteners','cad_task_fastener_locations'),
               'wi_joint_rules':('joining_calculations','joining_tooling'),
               'wi_loop':('wi_reviewed_joining',),
               'wi_precedence':('wi_prereq_bridge','wi_loop')}
        for parent in (*parents,*extra.get(identity,())):
            if parent!=identity:self.ensure(parent)
        if identity in {'joining_tooling','wi_joint_rules'} and 'joining_drafts' in self.inputs:self.ensure('wi_proposals')
        self.invoke(owner)

    def resolve(self,value,runtime=None,depth=0):
        if depth>50:raise ValueError('Input reference nesting exceeded')
        roots={**self.products,'runtime':runtime or {}}
        if isinstance(value,dict):
            if set(value)=={'$ref'} or set(value)=={'$record'}:
                key=value.get('$ref',value.get('$record'))
                try:result=public_path(roots,key)
                except (KeyError,IndexError) as exc:raise MissingInput('Missing upstream product: '+str(key)) from exc
                if '$record' in value:
                    if not isinstance(result,VersionedRecord):raise ValueError('Record reference requires a native versioned record')
                    return result.as_reference()
                return result
            return {k:self.resolve(v,runtime,depth+1) for k,v in value.items()}
        if isinstance(value,list):return tuple(self.resolve(v,runtime,depth+1) for v in value)
        return value

    def write(self,name,value):
        path=self.directory/(name+'.json')
        temporary=path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(serializable(value),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        os.replace(temporary,path)

    def record(self,owner,status,**extra):
        row={'owner':owner,'status':status,**extra};self.stages.append(row)
        self.write('workflow-status',{'schema_version':'native-workflow-run/1','run_id':self.run_id,'stages':self.stages,
            'status':'running','release_authorized':False})
        self.progress(row)

    def context(self):
        base=self.products['source'].context
        refs={r.record_id:r for r in base.dependencies}
        for ref in self.declared_evidence:
            if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Declared evidence conflicts with source evidence')
            refs[ref.record_id]=ref
        for result in self.products.values():
            result=getattr(result,'result',result)
            if isinstance(result,VersionedRecord):
                ref=result.as_reference()
                if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Native result conflicts with an existing evidence revision')
                refs[ref.record_id]=ref
        if 'parse' in self.products:
            from .cad_bom_matcher import bom_reference
            ref=bom_reference(self.products['parse']);refs[ref.record_id]=ref
            for basis in self.products['parse'].bases:
                ref=basis.evidence
                if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('BOM quantity evidence conflicts with current records')
                refs[ref.record_id]=ref
        return base.validated_replace(sources=tuple(SourceBinding(source_id=s.source_id,revision=s.revision,content_sha256=s.content_sha256)
            for s in self.products['sources']),dependencies=tuple(refs.values()))

    def prepare(self):
        settings=self.settings_snapshot
        self.products['settings']=settings
        dependencies=tuple(SettingsDependency(consumer_id=c.consumer_id,snapshot_sha256=settings.fingerprint(),
            relevant_settings_sha256=settings.for_consumer(c.consumer_id).relevant_fingerprint()) for c in settings.request.consumers)
        self.record('wi_settings','reported',issues=[i.message for i in settings.issues]);self.write('wi_settings',settings)
        self.write('workflow-inputs',self.inputs)
        input_path=self.directory/'workflow-inputs.json'
        input_hash=sha256(input_path.read_bytes()).hexdigest()
        input_record=VersionedRecord(record_id='workflow-inputs:'+self.run_id,revision=input_hash)
        input_source=SourceRecord(source_id='engineering-inputs',revision=input_hash,kind='prepared_input',
            declared_format='native-workflow-inputs/1',location=str(input_path),availability='available',content_sha256=input_hash)
        self.products['input_record']=input_record
        digest=sha256(self.source.read_bytes()).hexdigest()
        sources=[SourceRecord(source_id='cad',revision=digest,kind='cad',declared_format='STEP Part 21',
            location=str(self.source),availability='available',content_sha256=digest),input_source]
        bom_path=self.inputs.get('bom',{}).get('path')
        if bom_path:
            bom_path=Path(bom_path).resolve()
            if not bom_path.is_relative_to(self.directory):raise ValueError('BOM must be captured within this run')
            if bom_path.is_file():
                bom_digest=sha256(bom_path.read_bytes()).hexdigest()
                sources.append(SourceRecord(source_id='bom',revision=bom_digest,kind='bom',declared_format=bom_path.suffix,
                    location=str(bom_path),availability='available',content_sha256=bom_digest))
        from . import plan
        instruction=InstructionRequest(request_id='workflow:'+self.run_id,revision='1',run_id=self.run_id,attempt=0,
            assembly_id=self.source.stem,assembly_revision=digest,build_quantity=1,
            scope='One uploaded CAD assembly, retained physical occurrences and explicitly supplied planning goals.',
            inputs={'sources':sources},mode_inputs=({'mode':'cad_bom','bom_source_id':'bom','cad_source_ids':('cad',)}
                if any(s.source_id=='bom' for s in sources) else {'mode':'prepared_candidate','prepared_source_id':'engineering-inputs',
                'prepared_record':input_record.as_reference()}),output={'profile':'validated_planning_draft',
                'destination':str(self.directory/'publication'),'collision_policy':'new_run_directory'},limits={})
        self.products['instruction']=instruction
        self.write('instruction-request',instruction)
        def source_progress(owner,product):
            if product is None:self.record(owner,'running')
            else:
                self.write(owner,product)
                self.record(owner,'reported',artifact=owner+'.json')
        package=prepare_step(self.source,interpretation=self.interpretation,request=plan.instruction_reference(instruction),settings=dependencies,progress=source_progress)
        self.products.update(source=package,sources=(package.source,input_source),placements=package.placements,
            cad_intake_validation=package.intake,cad_native_adapter=package.adapted,cad_structure=package.structured,
            cad_metadata=package.metadata,cad_task_parts=package.catalog,cad_task_features=package.features,cad_coverage=package.coverage)
        try:self.prepare_bom()
        except (ValueError,KeyError,TypeError,OSError) as exc:
            self.record('parse','needs_information',issues=[str(exc)])
        from .workflow_bindings import configuration
        self.products['cad_configuration']=configuration(self)
        self.write('cad-configuration',self.products['cad_configuration'])

    def refresh_coverage(self):
        """Reconcile executed CAD owners through the existing coverage owner."""
        import cad_interpretation_coverage as coverage
        source=self.products.get('source')
        if source is None:return
        fields={'intake':'cad_intake_validation','adapters':'cad_native_adapter',
            'structure':'cad_structure','metadata':'cad_metadata','catalogue':'cad_task_parts',
            'features':'cad_task_features','mates':'cad_task_mates','fasteners':'cad_task_fasteners',
            'properties':'cad_task_properties','locations':'cad_task_fastener_locations'}
        packages={field:self.products[key] for field,key in fields.items() if key in self.products}
        from .coverage_cache import runtime_key
        try:cache_key=(coverage.owner_stamp(),runtime_key(packages))
        except (TypeError,ValueError):cache_key=None
        if cache_key is not None and getattr(self,'_coverage_cache_key',None)==cache_key and self.products.get('cad_coverage') is getattr(self,'_coverage_cache_package',None):
            return
        self.record('cad_coverage','running')
        # Never leave an earlier, incomplete report available if current evidence fails.
        self.products.pop('cad_coverage',None)
        try:
            results={field:package.result for field,package in packages.items()}
            revision=sha256(canonical_json_bytes({field:result.as_reference().model_dump(mode='json')
                for field,result in results.items()})).hexdigest()
            request=source.coverage.result.request.validated_replace(
                revision=revision,owner_sha256=coverage.owner_stamp(),**results)
            package=coverage.build_interpretation_coverage(request,coverage.CoverageRuntime(tuple(packages.values())))
            self.write('cad_coverage',package)
            self.products['cad_coverage']=package
            self._coverage_cache_key=cache_key
            self._coverage_cache_package=package
            self.record('cad_coverage','reported',artifact='cad_coverage.json')
        except (ValueError,KeyError,TypeError) as exc:
            self.record('cad_coverage','needs_information',issues=[str(exc)])

    def prepare_bom(self):
        """BOM stays source-owned; absence does not synthesize a manufacturing BOM."""
        from . import plan
        config=self.inputs.get('bom')
        if not config:
            self.record('parse','needs_information',missing=['Matching BOM file and explicit quantity basis']);return
        path=Path(config['path']).resolve()
        if not path.is_file():raise ValueError('BOM source is missing')
        # The caller has already captured uploads beneath this run directory.
        if not path.is_relative_to(self.directory):raise ValueError('BOM must be an uploaded, captured source within this run')
        import sys
        backend=Path(__file__).resolve().parents[1]/'backend'
        if str(backend) not in sys.path:sys.path.insert(0,str(backend))
        from app.services.bom_parser import parse_bom
        from .assembly_contracts import SourceRecord
        parsed=parse_bom(path,use_configured_model=False)
        data=path.read_bytes();digest=sha256(data).hexdigest()
        source=SourceRecord(source_id='bom',revision=digest,kind='bom',declared_format=path.suffix,
            location=str(path),availability='available',content_sha256=digest)
        bases=tuple(plan.QuantityBasis.model_validate(x) for x in config.get('quantity_bases',()))
        bom=plan.adapt_prepared_bom(parsed,source,bases)
        self.products.update(parse=bom,bom_originals={'bom':data},sources=(*self.products['sources'],source))
        self.write('parse',bom);self.record('parse','reported',issues=[i.message for i in bom.issues])

    def requirement_requests(self, context):
        """Transport explicitly supplied definition/feature requests to node 4.

        Matching comparisons remain occurrence/row scoped in their own payload;
        this boundary never promotes them to definition-wide requirements.
        """
        from .assembly_requirements import RequirementsRequest
        definitions = {d.definition_id for d in self.products['cad_structure'].result.structure.definitions}
        requests = []
        for supplied in self.inputs.get('requirements', ()):
            data = self.resolve(supplied)
            data.setdefault('context', self.context())
            request = RequirementsRequest.model_validate(data)
            request.context.assert_extension_of(context)
            if request.part_id not in definitions:
                raise ValueError('Requirement part_id must identify a current CAD definition; occurrence/BOM row comparisons retain their original scope')
            requests.append(request)
        if len({r.record_id for r in requests}) != len(requests):
            raise ValueError('Duplicate requirement request identities')
        return tuple(requests)

    def request_for(self,owner,overrides=None,runtime=None):
        module=importlib.import_module(owner.module)
        model=getattr(module,owner.request) if owner.request else None
        given=self.inputs.get('owners',{}).get(owner.id,{}) if overrides is None else overrides
        if set(given)-{'request','arguments'}:raise ValueError('Each owner accepts request and arguments data only')
        request=dict(given.get('request',{}))
        if model:
            fields=model.model_fields
            for key,path in owner.defaults:
                if key not in request:
                    try:request[key]=public_path(self.products,path)
                    except (KeyError,IndexError):pass
            if 'record_id' in fields:request.setdefault('record_id',self.run_id+':'+owner.id)
            if 'revision' in fields:request.setdefault('revision','1')
            if 'owner_sha256' in fields:request.setdefault('owner_sha256',module.owner_stamp())
            if 'engine' in fields and hasattr(module,'engine_stamp'):request.setdefault('engine',module.engine_stamp())
            if 'context' in fields and 'context' not in request:
                context=self.context()
                if owner.id in {'plan_matcher','wi_interfaces'}:
                    # Coverage is refreshed for scene publication, not an input
                    # to matching or native connection evidence. Do not mix its revisions into those requests.
                    coverage=self.products.get('cad_coverage')
                    if coverage is not None:
                        context=context.validated_replace(dependencies=tuple(
                            r for r in context.dependencies if r.record_id!=coverage.result.record_id))
                request['context']=context
            if 'planning_request' in fields:request.setdefault('planning_request',self.context().request)
            # Several CAD owners use local tolerance/settings models, not the
            # global PlanningSettings snapshot. Preserve their own defaults.
            if 'settings' in fields and fields['settings'].annotation is type(self.products['settings']):
                request.setdefault('settings',self.products['settings'])
            self.native_defaults(owner,request,given)
            missing=[key for key,field in fields.items() if field.is_required() and key not in request]
            if missing:raise MissingInput('Supply '+', '.join(missing))
            request=model.model_validate(self.resolve(request,runtime))
            if runtime and 'execution' in runtime and owner.id in {'wi_state_motion','wi_state_support','wi_attach'}:
                from .validation_source_bridge import bind_sources
                current=runtime['execution'];old=request.execution
                transported=bind_sources(old,current.source_context)
                if transported!=current:raise ValueError('Specialist request differs from current exact execution')
                request=request.validated_replace(execution=current)
            if owner.id in {'wi_execution','wi_state_motion','wi_state_support','wi_attach'}:
                from .validation_source_bridge import capture, bind_sources
                execution=request if owner.id=='wi_execution' else request.execution
                keys=('cad_osha','handling_context','workplace_context','wi_reviewed_joining','joining_tooling','wi_independent')
                sources={v.owner:v for v in execution.source_context}
                for key in keys:
                    if key in self.products:
                        current=capture(key,self.products[key])
                        if key in sources and sources[key].reference!=current.reference:
                            raise ValueError('Stale execution source: '+key)
                        sources[key]=current
                if sources:
                    execution=bind_sources(execution,tuple(sources.values()))
                    request=execution if owner.id=='wi_execution' else request.validated_replace(execution=execution)
            if owner.id=='wi_native':
                sources={s.owner:s.reference for s in request.execution.source_context}
                for key in ('cad_osha','handling_context','workplace_context','wi_reviewed_joining','joining_tooling','wi_independent'):
                    if key in self.products and sources.get(key)!=self.products[key].as_reference():
                        raise ValueError('Evidence verification omits or changes current context source: '+key)
            from .validation_settings_bridge import OWNERS as SETTINGS_OWNERS, bind as bind_validation_settings
            if owner.id in SETTINGS_OWNERS:
                binding=bind_validation_settings(self.settings_snapshot,owner.id,request)
                self.write('settings-for-'+owner.id,binding)
                if owner.id=='wi_search_bridge':
                    self.write('settings-for-wi_sequence',bind_validation_settings(self.settings_snapshot,'wi_sequence',request))
            current_fields={'wi_search_bridge':{'journal':'wi_state'},
                'wi_review':{'journal':'selected_journal','candidate':'search_outcome.incumbent','evidence':'verified_evidence'},
                'wi_output':{'coverage':'wi_review'},'wi_adapter':{'content':'wi_output'},
                'wi_illustrations':{'recipe':'wi_adapter'},'wi_generate':{'conversion':'wi_adapter','illustration_result':'wi_illustrations'}}
            for field,path in current_fields.get(owner.id,{}).items():
                if path.split('.')[0] in self.products and getattr(request,field)!=public_path(self.products,path):
                    raise ValueError('Stale current '+owner.id+' input: '+field)
            routes=self.inputs.get('planning_feedback',{}).get(owner.id,())
            if routes:
                from .planning_feedback_bridge import consume
                original=request
                reports=[]
                for route in routes:
                    source=self.products.get(route['source_owner'])
                    if source is None:raise MissingInput('Feedback source is unavailable: '+route['source_owner'])
                    audits=None
                    if route['source_owner']=='wi_search_bridge' and isinstance(source,tuple):
                        source,audits=source
                    native=self.resolve(route.get('native'))
                    # Every route targets the original caller request; merge only
                    # the owner-validated evidence/feedback fields between routes.
                    updated,report=consume(owner.id,original,route['source_owner'],source,
                        route['source'],route['target'],native)
                    if audits is not None:report['audits']=serializable(audits)
                    refs={r.record_id:r for r in request.evidence}
                    for ref in updated.evidence:
                        if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Conflicting feedback sources')
                        refs[ref.record_id]=ref
                    changes={'evidence':tuple(refs.values())}
                    if native is not None:
                        changes['feedback']=(*request.feedback,*updated.feedback[len(original.feedback):])
                        if owner.id=='wi_selection':changes['states']=tuple(dict.fromkeys((*request.states,*updated.states)))
                    request=request.validated_replace(**changes)
                    reports.append(report)
                self.feedback_reports[owner.id]=reports
                self.write(owner.id+'-feedback',reports)
            if owner.id=='wi_structural' and 'base_retry' in self.inputs:
                from .base_candidate_retry import bind_retry
                retry=self.inputs['base_retry']
                if retry['attempt'] in self.used_candidate_retries:raise ValueError('Base retry already consumed')
                selected=self.products.get('wi_selection')
                if selected is None:raise MissingInput('Current base selection is required for a retry')
                if RecordReference.model_validate(retry['selection'])!=selected.as_reference():
                    raise ValueError('Stale base retry selection')
                request=bind_retry(request,selected,self.products['requests'].get('wi_selection',selected.request),retry['attempt'])
            if owner.id=='wi_reviewed_joining':
                current=self.connection_evidence(owner.id)
                if request.validation_request.connections.as_reference()!=current.as_reference():
                    raise ValueError('Joining handoff validation uses stale connection evidence')
                if 'recipe' in self.inputs:
                    from .recipe_joining_bridge import bind_recipe_joining
                    request=bind_recipe_joining(self.resolve(self.inputs['recipe']),request)
            supplied=getattr(request,'context',None)
            if owner.id in {'wi_state_motion','wi_state_support','wi_attach','wi_native'}:
                supplied=request.execution.journal.accepted.context
            elif owner.id=='wi_execution':supplied=request.journal.accepted.context
            elif owner.id=='wi_motion':supplied=request.environment.context
            if isinstance(supplied,ContractContext):
                current=self.context()
                if (supplied.assembly_id,supplied.assembly_revision,supplied.request)!=(current.assembly_id,current.assembly_revision,current.request):
                    raise ValueError('Owner input targets another uploaded assembly/instruction revision')
                bindings={s.source_id:s for s in current.sources}
                if {s.source_id:s for s in supplied.sources}!=bindings:
                    raise ValueError('Owner input omits or changes captured source bindings')
                if {s.consumer_id:s for s in supplied.settings}!={s.consumer_id:s for s in current.settings}:
                    raise ValueError('Owner input changes current planning settings')
        if owner.id=='wi_prereq_bridge':
            for field,key in (('selection','wi_selection'),('plan','wi_action_plan')):
                if getattr(request,field)!=self.products[key]:
                    raise ValueError('Prerequisite handoff uses stale '+field)
        arguments={key:public_path(self.products,path) for key,path in owner.arguments}
        arguments.update(self.resolve(given.get('arguments',{}),runtime))
        if owner.id=='wi_scene':
            from .assembly_scene_adapter import SceneRuntime
            arguments['runtime']=SceneRuntime(self.products['cad_task_parts'],self.products['plan_matcher'])
        if owner.id in {'wi_precedence','wi_state'}:
            for key,path in owner.arguments:
                if arguments[key]!=public_path(self.products,path):
                    raise ValueError('Current '+owner.id+' input cannot be overridden: '+key)
        if owner.id=='wi_precedence':
            for name,key in [('base','wi_prereq_bridge'),('compilation','wi_loop')]:
                if key in self.products:
                    if name in arguments and arguments[name]!=self.products[key]:
                        raise ValueError('Prerequisite source differs from current '+key)
                    arguments[name]=self.products[key]
        if owner.id=='wi_precedence':
            from .validation_source_bridge import capture
            from .prerequisite_source_bridge import translate, RuleMapping
            sources=[]
            for key in ('cad_osha','wi_reviewed_joining'):
                if key in self.products:sources.append(capture(key,self.products[key]))
            mappings=tuple(RuleMapping.model_validate(m) for m in self.resolve(self.inputs.get('prerequisite_handoffs',())))
            if any(m.source==getattr(self.products.get('search_outcome'),'as_reference',lambda:None)() for m in mappings):
                sources.append(capture('wi_search_bridge',self.products['search_outcome'],self.products['requests'].get('wi_search_bridge')))
            if sources or mappings:
                rules,evidence=translate(self.products['wi_action_plan'],sources,mappings)
                arguments['rules']=(*arguments.get('rules',()),*rules)
                arguments['evidence']=tuple(dict.fromkeys((*arguments.get('evidence',()),*evidence)))
        return module,request,arguments

    def connection_evidence(self, consumer, request=None):
        """Serve bounded native queries/reuse to the frozen connection consumers.

        The connection owner revalidates stored evidence; this never dispatches
        joining or CAD recognition recursively to fill missing query fields.
        """
        from . import assembly_interfaces as connections
        if consumer not in {'wi_cad_entry','wi_proposals','wi_joint_rules','wi_reviewed_joining',
                            'wi_geometry_actions','wi_independent','joining_calculations','joining_tooling'}:
            raise ValueError('Unknown connection-query consumer')
        if request is None:
            self.ensure('wi_interfaces')
            result=self.products.get('wi_interfaces')
            if result is None:raise MissingInput('Current connection-owner evidence is unavailable')
            result=connections.reload_connections(result.model_dump_json(),result.request)
        else:
            request=connections.ConnectionRequest.model_validate(request)
            connections._same_context_inputs(request.context,self.context())
            result=connections.query_connections(request)
        self.write('connections-for-'+consumer,result)
        return result

    def native_defaults(self,owner,request,given):
        """Adapt exact products to each consumer without changing engineering facts."""
        # These fields have no automatic producer in this adapter. Report their
        # absence before replaying large connection snapshots, especially when
        # downstream dependency checks revisit the same blocked owner.
        explicit = {'joining_calculations': ('jobs',),
                    'joining_tooling': ('combinations', 'policy', 'as_of')}
        absent = [key for key in explicit.get(owner.id, ()) if key not in request]
        if absent:
            raise MissingInput('Supply '+', '.join(absent))
        if owner.id=='wi_interfaces' and 'queries' not in request and 'scene' in request:
            from .connection_query_bridge import scene_queries
            request['queries']=scene_queries(request['scene'],request.get('max_records',200000))
        if owner.id in {'wi_review','wi_output'}:
            from .validation_source_bridge import capture
            from .instruction_source_bridge import requirements
            sources={}
            for verified in self.products.get('verified_evidence',()):
                for source in verified.context_originals:sources[source.reference]=source
            for key in ('cad_osha','wi_reviewed_joining'):
                if key in self.products:
                    source=capture(key,self.products[key]);sources[source.reference]=source
            if owner.id=='wi_review':
                from .assembly_contracts import RequirementRecord
                supplied=[RequirementRecord.model_validate(v) for v in self.resolve(request.get('requirements',()))]
                for required in (*self.products.get('workflow_requirements',()),*requirements(sources.values())):
                    same=next((r for r in supplied if r.requirement_id==required.requirement_id),None)
                    if same is not None and same!=required:raise ValueError('Stale coverage safety requirement')
                    if same is None:supplied.append(required)
                request['requirements']=tuple(supplied)
            else:
                from .validation_source_bridge import OriginalSource
                supplied=[OriginalSource.model_validate(v) for v in self.resolve(request.get('source_context',()))]
                for source in sources.values():
                    if source.owner not in {'cad_osha','wi_reviewed_joining'}:continue
                    if any(s.reference.record_id==source.reference.record_id and s!=source for s in supplied):
                        raise ValueError('Stale instruction source')
                    if source not in supplied:supplied.append(source)
                request['source_context']=tuple(supplied)
                if 'recipe' in self.inputs:
                    from .instruction_source_bridge import authored_content
                    from .cad_instruction_output import ContentDeclaration
                    declarations=tuple(ContentDeclaration.model_validate(v) for v in self.resolve(request.get('declarations',())))
                    request['declarations']=authored_content(self.resolve(self.inputs['recipe']),
                        request['coverage'].request.journal.plan.catalogue,declarations)
        if owner.id=='wi_auto' and 'wi_independent' in self.products and self.products['wi_independent'].request.selected_scope_ids:
            from .instruction_source_bridge import unit_hypotheses
            units=self.products['wi_independent']
            expected=unit_hypotheses(units,units.request.selected_scope_ids)
            if 'units' not in request:request['units']=expected
            else:
                from .cad_sequence_proposal import UnitHypothesis
                supplied=tuple(UnitHypothesis.model_validate(v) for v in self.resolve(request['units']))
                if supplied!=expected:raise ValueError('Diagnostic units differ from original selected candidates')
        if owner.id=='wi_auto' and all(k in self.products for k in ('wi_scene','cad_task_properties','wi_interfaces')):
            from .proposal_input_bridge import proposal_inputs,envelope_model
            values=proposal_inputs(self.products['wi_scene'].result,self.products['cad_task_properties'].result,self.products['wi_interfaces'])
            for key,value in values.items():request.setdefault(key,value)
            if request.get('model') is None:request['model']=envelope_model(self.products['wi_scene'].result)
            # This diagnostic view retains geometry but binds current answer-source provenance.
            context=request['context'];model=request['model']
            if hasattr(model,'context') and model.context!=context:
                request['model']=model.validated_replace(record_id=model.record_id+':diagnostic',revision=context.fingerprint(),context=context)
        if owner.id=='wi_adapter' and 'recipe' in self.inputs and 'presentation' not in request:
            from .assembly_contracts import RecipeHandoff
            recipe=RecipeHandoff.model_validate(self.resolve(self.inputs['recipe']))
            content=request.get('content')
            if content is None or recipe.catalogue!=content.request.coverage.request.journal.plan.catalogue:
                raise ValueError('Authored presentation targets another canonical catalogue')
            request['presentation']=tuple(dict(step_id=s.step_id,actions=s.actions) for s in recipe.recipe.steps)
        if owner.id=='wi_native' and 'wi_execution' in self.products:
            execution=self.products['requests'].get('wi_execution')
            if execution is not None:
                key=execution.fingerprint()
                request.setdefault('execution',execution)
                request.setdefault('payloads',tuple(self.original_payloads.get(key,())))
                if key in self.original_paths:request.setdefault('paths',self.original_paths[key])
                if key in self.original_motions:request.setdefault('motions',tuple(self.original_motions[key].values()))
        if owner.id=='wi_independent' and 'selected_base' not in request and 'wi_selection' in self.products:
            request['selected_base']=self.products['wi_selection']
        if owner.id=='wi_loop' and 'selected_scope_ids' not in request and 'units' in request:
            from .subassembly_planner import verified_result
            selected=verified_result(self.resolve(request['units'])).request.selected_scope_ids
            if selected:request['selected_scope_ids']=selected
        if owner.id=='wi_geometry_actions' and 'wi_selection' in self.products:
            from .base_geometry_bridge import orientation_from_selection
            orientation=orientation_from_selection(self.products['wi_selection'],self.resolve(request['connections']))
            if 'orientation' in request:
                from .geometry_actions import OrientationInput
                supplied=OrientationInput.model_validate(self.resolve(request['orientation']))
                if (supplied.pose.parent_frame_id,supplied.pose.matrix)!=(orientation.pose.parent_frame_id,orientation.pose.matrix):
                    raise ValueError('Geometry orientation differs from selected base')
            else:request['orientation']=orientation
            refs={r.record_id:r for r in map(RecordReference.model_validate,self.resolve(request.get('evidence',())))}
            for ref in orientation.evidence:
                if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Stale selected orientation evidence')
                refs[ref.record_id]=ref
            request['evidence']=tuple(refs.values())
        if owner.id=='wi_geometry_actions' and 'wi_reviewed_joining' in self.products:
            joining=self.products['wi_reviewed_joining']
            connection=self.resolve(request['connections'])
            if joining.validation.request.connections.as_reference()!=connection.as_reference():
                raise ValueError('Geometry and joining use different current connections')
            refs={r.record_id:r for r in map(RecordReference.model_validate,self.resolve(request.get('evidence',())))}
            ref=joining.as_reference()
            if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Stale geometry joining evidence')
            refs[ref.record_id]=ref
            request['evidence']=tuple(refs.values())
        if 'connections' in request and 'connections' not in given.get('request',{}) and owner.id in {
                'wi_proposals','wi_joint_rules','wi_geometry_actions','wi_independent','joining_calculations','joining_tooling'}:
            request['connections']=self.connection_evidence(owner.id)
        if owner.id in {'joining_tooling','wi_joint_rules'} and 'joining_drafts' in self.inputs:
            from .joining_draft_bridge import DraftJoiningInput,draft_specifications,draft_tooling_jobs,draft_context
            supplied=DraftJoiningInput.model_validate(self.inputs['joining_drafts'])
            result=self.products.get('wi_proposals')
            if result is None:raise MissingInput('Current joining proposals are required for explicit draft scopes')
            field='jobs' if owner.id=='joining_tooling' else 'specifications'
            if field not in request:
                if owner.id=='joining_tooling':
                    jobs,specifications=draft_tooling_jobs(result,result.request,supplied)
                    request[field]=jobs
                else:
                    specifications=draft_specifications(result,result.request,supplied)
                    request[field]=specifications
                request['context']=draft_context(self.resolve(request['context']),result,supplied,specifications)
        if owner.id=='wi_joint_rules' and 'welding' in self.inputs:
            from .welding_input_bridge import WeldingInput, bind_welding_input
            if 'specifications' in request:
                raise ValueError('Welding input conflicts with explicit specifications')
            supplied=WeldingInput.model_validate(self.resolve(self.inputs['welding']))
            request['specifications']=bind_welding_input(supplied,request['connections'],request['context'])
        if owner.id in {'joining_tooling','wi_joint_rules'} and 'calculations' not in request and 'joining_calculations' in self.products:
            from joining_engineering_calculations import calculation_handoff
            result=self.products['joining_calculations']
            consumer='Joining tooling requirements' if owner.id=='joining_tooling' else 'Joining specification validator'
            request['calculations']=calculation_handoff(result,result.request,consumer)
        if owner.id=='wi_joint_rules' and 'tooling' not in request and 'joining_tooling' in self.products:
            from joining_tooling_requirements import tooling_handoff
            result=self.products['joining_tooling']
            request['tooling']=tooling_handoff(result,result.request,'Joining specification validator')
        if owner.id=='wi_reviewed_joining':request.setdefault('consumer','Assembly action catalogue')
        consumers={'wi_support_bridge':'Base planning input handoff','wi_independent':'Independent subassembly planning',
                   'wi_loop':'Subassembly action compiler','wi_action_plan':'Assembly action catalogue'}
        if owner.id in consumers and 'joining' in request and 'joining' not in given.get('request',{}):
            from .reviewed_joining_bridge import reload_joining_handoff, _package
            parent=request['joining']
            parent=reload_joining_handoff(parent.model_dump_json(),parent.request,parent.request.consumer)
            if parent.request.consumer!=consumers[owner.id]:
                request['joining']=_package(parent.request.validated_replace(
                    record_id=parent.request.record_id+':'+owner.id,consumer=consumers[owner.id]),parent.validation)
                self.write(owner.id+'-joining',request['joining'])
            if 'context' in request:
                context=ContractContext.model_validate(self.resolve(request['context']))
                ref=request['joining'].as_reference()
                refs={r.record_id:r for r in context.dependencies}
                if ref.record_id in refs and refs[ref.record_id]!=ref:
                    raise ValueError('Stale consumer joining evidence')
                refs[ref.record_id]=ref
                request['context']=context.validated_replace(dependencies=tuple(refs.values()))
        if owner.id=='wi_action_plan' and 'model' not in given.get('request',{}):
            parent=request['joining'];model=request.get('model')
            if model is None:raise MissingInput('A source-bound scene model is required')
            request['model']=self.planning_model or model.validated_replace(context=parent.request.context,joints=tuple(
                AssemblyJoint(joint_id=s.joint_id,occurrence_ids=s.occurrence_ids,
                    connection_evidence=(parent.validation.request.connections.as_reference(),),specification=s.as_reference())
                for s in parent.validation.request.specifications))
        if owner.id=='wi_generate':
            request.setdefault('title',self.inputs.get('title') or self.source.stem+' — assembly instructions')
            request.setdefault('html_location','09_work_instructions.html')
        if owner.id=='wi_illustrations':
            converted=request.get('recipe')
            if converted is None or converted.handoff is None:raise MissingInput('A complete native recipe is required before illustration')
            request.setdefault('assets',tuple({'step_id':s.step_id,'required':True,
                'reason':'CAD workflow requests a source-bound illustration for every instruction step.'} for s in converted.handoff.recipe.steps))
            if 'meshes' not in request:request['meshes']=self.scene_meshes(converted)

        if owner.id=='wi_geometry_actions':
            from .cad_weld_draft import action_request
            automatic=action_request(self.resolve(request['connections']))
            for name in ('scopes','policy','orientation'):
                request.setdefault(name,getattr(automatic,name))
            refs={r.record_id:r for r in map(RecordReference.model_validate,self.resolve(request.get('evidence',())))}
            for reference in automatic.evidence:
                if reference.record_id in refs and refs[reference.record_id]!=reference:
                    raise ValueError('Conflicting automatic geometry evidence')
                refs[reference.record_id]=reference
            request['evidence']=tuple(refs.values())

    def scene_meshes(self,converted):
        from . import cad_instruction_illustrations as drawing
        package=self.products.get('wi_scene')
        if package is None:return ()
        package.assert_current(package.result.request)
        records={g.definition_id:g for g in package.result.geometry}
        placements={p.occurrence_id:p.occurrence_from_geometry for p in package.result.request.placements}
        cat=converted.handoff.catalogue
        meshes=[]
        for occurrence in cat.model.inputs.occurrences:
            geometry=records.get(occurrence.definition_id)
            mapping=placements.get(occurrence.occurrence_id)
            if not geometry or geometry.status!='loaded' or mapping is None:continue
            shape=package.geometry[geometry.resource_id]
            vertices,triangles=shape.tessellate(0.1,0.1)
            matrix=mapping.matrix
            points=tuple(tuple(sum(matrix[4*i+j]*v.toTuple()[j] for j in range(3))+matrix[4*i+3] for i in range(3)) for v in vertices)
            # The mesh is display geometry, not a collision or tolerance model.
            evidence=VersionedRecord(record_id='step-tessellation:'+occurrence.occurrence_id,
                revision=sha256(canonical_json_bytes({'source':geometry.model_dump(mode='json'),'vertices':points,
                    'triangles':triangles,'linear_deflection_mm':0.1,'angular_deflection_radians':0.1})).hexdigest())
            meshes.append(drawing.CadMesh(record_id=evidence.record_id,revision=evidence.revision,
                object_id=occurrence.occurrence_id,source_object=drawing.occurrence_source(occurrence,cat.context),
                geometry_key=occurrence.geometry_reference,local_frame_id=mapping.parent_frame_id,
                vertices_mm=points,triangles=triangles,tessellation_evidence=(package.result.geometry_receipt.as_reference(),evidence.as_reference())))
        return tuple(meshes)

    def retry_with_answers(self, owner, action):
        """Keep the live call stack and upstream products at an input boundary."""
        while True:
            result=action()
            row=next((s for s in reversed(self.stages) if s['owner']==owner),{})
            if owner=='ops_context' and self.inputs.get('owners',{}).get(owner,{}).get('request',{}).get('reference_documents')=='unavailable_generate':
                # Absence is a user decision, not a fabricated operation source or approval.
                # Request the existing geometry proposal owner; its own missing inputs
                # remain stage-local questions. Never require a prewritten procedure.
                self.write('operation-generation-request',{'reference_documents':'unavailable',
                    'requested_action':'generate_from_cad_bom','source':self.products['input_record'].model_dump(mode='json'),
                    'release_authorized':False})
                self.record('ops_context','generation_requested',issues=['No reference documents supplied; generating a CAD review proposal.'])
                self.ensure('wi_auto')
                return result
            if not self.await_answers or not (row.get('status')=='needs_information' or row.get('native_status')=='needs_information'):
                return result
            packet=self.await_answers(owner)
            self.inputs=packet['inputs']
            # Keep initial inputs immutable; each answer package is a distinct source.
            path=Path(packet['path']);digest=sha256(path.read_bytes()).hexdigest()
            identity='answers:'+digest
            record=VersionedRecord(record_id=identity,revision=digest)
            self.products['input_record']=record
            self.products['sources']=(*self.products.get('sources',()),SourceRecord(
                source_id=identity,revision=digest,kind='prepared_input',declared_format='native-workflow-inputs/1',
                location=str(path),availability='available',content_sha256=digest))
            self.products.pop(owner,None)
            self.products['requests'].pop(owner,None)
            self.invalidate_consumers(owner)

    def invoke(self,owner):
        return self.retry_with_answers(owner.id,lambda:self.invoke_once(owner))

    def invoke_once(self,owner):
        downstream={'wi_search_bridge','wi_review','wi_output','wi_adapter','wi_illustrations','wi_generate','wi_auto','wi_action_motion'}
        if owner.id in downstream:
            self.products.pop(owner.id,None)
            self.products['requests'].pop(owner.id,None)
            self.invalidate_consumers(owner.id)
            if owner.id=='wi_search_bridge':
                for key in ('search_outcome','selected_journal','verified_evidence','prepared_search'):
                    self.products.pop(key,None)
                self.execution_requests.clear();self.execution_results.clear()
                self.original_payloads.clear();self.original_paths.clear();self.original_motions.clear()
                self.resumed_evidence=()
        if owner.id in {'wi_joint_rules','wi_reviewed_joining','wi_support_bridge','wi_structural','wi_base',
                        'wi_selection','wi_independent','wi_geometry_actions','wi_loop','wi_action_plan',
                        'wi_prereq_bridge','wi_precedence','wi_state','wi_start','wi_motion',
                        'wi_state_motion','wi_state_support','wi_attach','wi_execution','wi_native'}:
            self.products.pop(owner.id,None)
            self.products['requests'].pop(owner.id,None)
            self.feedback_reports.pop(owner.id,None)
        if owner.id in {'wi_loop','wi_action_plan'}:self.products.pop('wi_independent_graph',None)
        if owner.id in {'wi_action_plan','wi_precedence'}:self.products.pop('constrained_plan',None)
        if owner.id in {'wi_action_plan','wi_auto'}:self.products.pop('diagnostic_handoff',None)
        deferred={'wi_motion','wi_state_motion','wi_state_support','wi_attach','wi_execution'}
        if owner.id in deferred and owner.id not in self.inputs.get('owners',{}):
            self.record(owner.id,'search_dispatch',issues=['Dispatched for exact proposed states during sequence search. No standalone input was supplied.'])
            return
        if owner.id=='wi_action_motion' and owner.id not in self.inputs.get('owners',{}):
            self.record(owner.id,'not_requested',issues=['Optional standalone motion study.'])
            return
        if owner.id=='wi_native' and 'verified_evidence' in self.products and owner.id not in self.inputs.get('owners',{}):
            self.record(owner.id,'reported',native_status='verified' if self.products['verified_evidence'] and all(e.status=='verified' for e in self.products['verified_evidence']) else 'incomplete',artifact='wi_native.json')
            return
        if owner.id=='wi_native':self.products.pop('verified_evidence',None)
        if owner.id in {'wi_execution','wi_native'}:self.invalidate_consumers(owner.id)
        missing=[key for key in owner.dependencies if key not in self.products]
        if missing:
            self.invalidate_consumers(owner.id)
            self.record(owner.id,'waiting_for_upstream',missing=missing);return
        self.record(owner.id,'running')
        succeeded=False
        try:
            module,request,arguments=self.request_for(owner)
            if owner.id=='wi_joint_rules' and 'wi_independent' in self.products:
                from .joining_ownership_bridge import ownership_feedback
                source=self.products['wi_independent']
                feedback=ownership_feedback(source,self.products['requests'].get('wi_independent',source.request),request)
                self.write('wi_joint_rules-ownership-feedback',feedback)
                if feedback['blocking_findings']:
                    raise MissingInput('; '.join(feedback['blocking_findings']))
            if request is not None:
                self.write(owner.id+'-request',request)
                self.products['requests'][owner.id]=request
            if owner.id=='wi_search_bridge':
                arguments.update(self.search_arguments())
                if 'search_checkpoint' in self.inputs:
                    from .assembly_sequence_planner import load_checkpoint
                    checkpoint=(self.directory/self.inputs['search_checkpoint']).resolve()
                    if not checkpoint.is_relative_to(self.directory):raise ValueError('Search checkpoint must be inside the captured run directory')
                    arguments['checkpoint']=load_checkpoint(checkpoint,request)
                    evidence_path=(self.directory/self.inputs.get('search',{}).get('evidence_checkpoint','wi_native.json')).resolve()
                    if not evidence_path.is_relative_to(self.directory):raise ValueError('Search evidence must be inside the captured run directory')
                    if evidence_path.is_file():
                        saved=arguments['checkpoint']
                        allowed={e.packet.validation.request.as_reference():e.packet.validation.receipts for b in (*saved.frontier,*saved.deferred,*saved.complete)
                            for e in b.journal.events if e.outcome.outcome=='accepted' and e.packet.validation}
                        self.resumed_evidence=self.load_search_evidence(evidence_path,request.journal.plan,allowed)
            if owner.id=='wi_execution':
                arguments['specialists']=self.specialist_dispatchers()
            if owner.id in {'wi_state_motion','wi_attach'}:
                config=self.inputs.get('specialists',{}).get(owner.id,{})
                arguments.update(self.specialist_arguments(owner.id,request,config,{'execution':request.execution,'paths':request.paths}))
            result=getattr(module,owner.method)(request,**arguments) if owner.request else getattr(module,owner.method)(**arguments)
            if owner.id=='wi_state' and 'state_checkpoint' in self.inputs:
                checkpoint=(self.directory/self.inputs['state_checkpoint']).resolve()
                if not checkpoint.is_relative_to(self.directory.resolve()):
                    raise ValueError('State checkpoint must be inside the captured run directory')
                result=module.JournalStore(checkpoint).load(arguments['plan'],arguments['constraints'])
            self.write(owner.id,result)
            self.products[owner.id]=result
            if owner.id=='wi_auto' and self.inputs.get('owners',{}).get('ops_context',{}).get('request',{}).get('reference_documents')=='unavailable_generate':
                from .review_draft import publish_review
                publish_review(self.directory/'wi_auto.json',self.directory,
                    self.inputs.get('title') or 'Assembly work instruction review')
            if owner.id=='wi_precedence':
                from .assembly_action_plan import attach_constraints
                attached=attach_constraints(self.products['wi_action_plan'],result)
                self.products['constrained_plan']=attached
                self.write('constrained_plan',attached)
            if owner.id=='wi_loop' or owner.id=='wi_action_plan' and result.compilation is not None:
                from .unit_action_graph import graph
                compilation=result if owner.id=='wi_loop' else self.products.get('wi_loop')
                if compilation is None:raise MissingInput('Current unit compilation is required for action mappings')
                boundary=graph(compilation,None if owner.id=='wi_loop' else result)
                self.products['wi_independent_graph']=boundary
                self.write('wi_independent_graph',boundary)
            if owner.id=='wi_structural' and 'base_retry' in self.inputs:
                self.used_candidate_retries.add(self.inputs['base_retry']['attempt'])
            if owner.id in {'wi_auto','wi_action_plan'} and 'diagnostic_mapping' in self.inputs:
                self.forward_diagnostic_mapping(self.resolve(self.inputs['diagnostic_mapping']))
            if owner.id=='wi_search_bridge':self.finish_search(request,result)
            if owner.id in {'wi_loop','wi_action_plan','wi_auto','wi_search_bridge','wi_review'}:
                self.update_planning_boundary()
            if owner.id=='wi_execution':
                self.execution_requests[request.fingerprint()]=request
                self.capture_execution(request,result)
            native=getattr(result,'result',result)
            status=getattr(native,'status',None)
            issues=[]
            if owner.id=='joining_calculations':
                issues=[r.original.record_id+': '+r.status for r in result.results if r.status!='calculated']
            elif owner.id=='joining_tooling':
                issues=[message for job in result.jobs for message in (*job.information_requests,*job.selection_conflicts)]
            elif owner.id=='wi_joint_rules':
                issues=[f.message for specification in result.specifications for f in specification.findings]
            elif owner.id=='wi_reviewed_joining':
                issues=[message for joint in result.joints for message in joint.unresolved]
            elif owner.id in {'wi_loop','wi_action_plan','wi_precedence'}:
                issues=list(result.issues)
            issues.extend(r['explanation'] for r in self.feedback_reports.get(owner.id,())
                          if r['status']=='needs_scoped_native_check')
            self.record(owner.id,'needs_information' if issues else 'reported',native_status=status,
                artifact=owner.id+'.json',issues=issues)
            succeeded=True
        except MissingInput as exc:self.record(owner.id,'needs_information',missing=[str(exc)])
        except ValidationError as exc:
            self.record(owner.id,'needs_information',issues=[{'field':'.'.join(map(str,e['loc'])),'message':e['msg']} for e in exc.errors(include_url=False,include_input=False)])
        except (ValueError,KeyError,TypeError) as exc:self.record(owner.id,'needs_information',issues=[str(exc)])
        except Exception as exc:self.record(owner.id,'failed',issues=[type(exc).__name__+': '+str(exc)])
        finally:
            if not succeeded:
                self.products.pop(owner.id,None)
                self.products['requests'].pop(owner.id,None)
            if owner.id in {'wi_reviewed_joining','wi_support_bridge','wi_structural','wi_base',
                            'wi_selection','wi_independent','wi_geometry_actions','wi_loop','wi_action_plan',
                            'wi_prereq_bridge','wi_precedence','wi_state','wi_start','wi_motion',
                            'wi_state_motion','wi_state_support','wi_attach','cad_osha','handling_context','workplace_context','joining_tooling'}:
                self.invalidate_consumers(owner.id)

    def invalidate_consumers(self,identity):
        """A refreshed or rejected source cannot leave old dependent plans active."""
        changed={identity}
        optional={'wi_independent':('wi_selection',),
                  'wi_geometry_actions':('wi_selection','wi_reviewed_joining'),
                  'wi_precedence':('wi_prereq_bridge','wi_loop','cad_osha','wi_reviewed_joining'),
                  'wi_state_motion':('wi_start','wi_motion'),
                  'wi_attach':('wi_start','wi_motion','wi_state_support'),
                  'wi_execution':('wi_state','wi_state_motion','wi_state_support','wi_attach','cad_osha','handling_context','workplace_context','wi_reviewed_joining','joining_tooling','wi_independent'),
                  'wi_native':('wi_execution',)}
        while True:
            downstream={o.id for o in OWNERS if any(p.split('.')[0] in changed
                for p in (*o.dependencies,*optional.get(o.id,()),*(p for _,p in (*o.defaults,*o.arguments))))}
            expanded=changed|downstream
            if expanded==changed:break
            changed=expanded
        for key in changed-{identity}:
            self.products.pop(key,None);self.products['requests'].pop(key,None);self.attempted.discard(key)
        if changed & {'wi_search_bridge','wi_review','wi_output','wi_adapter','wi_illustrations','wi_generate'}:
            self.products.pop('wi_independent_gap',None)
            for key in ('review_snapshot','wi_decisions'):self.products.pop(key,None)
            manifest=self.directory/'instructions.json'
            retain_review=False
            if 'wi_auto' not in changed and 'wi_auto' in self.products and manifest.is_file():
                try:retain_review=json.loads(manifest.read_text(encoding='utf-8')).get('profile')=='engineering_review_draft'
                except (ValueError,OSError):pass
            if not retain_review:
                for name in ('instructions.html','instructions.json'):
                    (self.directory/name).unlink(missing_ok=True)
        if {'wi_action_plan','wi_precedence'} & changed:
            if identity!='wi_precedence':self.products.pop('constrained_plan',None)
            if identity!='wi_action_plan':self.products.pop('diagnostic_handoff',None)
        if {'wi_state','wi_execution'} & changed:
            for key in ('verified_evidence','search_outcome','selected_journal'):
                self.products.pop(key,None)
            self.execution_requests.clear();self.execution_results.clear()
            self.original_payloads.clear();self.original_paths.clear();self.original_motions.clear()
        if identity not in {'wi_loop','wi_action_plan'} and 'wi_loop' in changed:
            self.products.pop('wi_independent_graph',None)

    def forward_diagnostic_mapping(self,mapping):
        from .cad_sequence_proposal import map_to_catalogue
        self.products.pop('diagnostic_handoff',None)
        proposal=self.products.get('wi_auto');plan=self.products.get('wi_action_plan')
        if proposal is None or plan is None:raise MissingInput('Current diagnostic proposal and canonical catalogue are required')
        current=self.products['requests'].get('wi_auto',proposal.request)
        result=map_to_catalogue(proposal,current,plan.catalogue,mapping)
        self.products['diagnostic_handoff']=result
        self.write('diagnostic_handoff',result)
        return result

    def update_planning_boundary(self):
        """Report the original unit/search/coverage handoff without new judgments."""
        coverage=self.products.get('wi_review')
        outcome=self.products.get('search_outcome')
        report={'schema_version':'unit-planning-handoff/1',
            'unit_graph':serializable(self.products.get('wi_independent_graph')),
            'diagnostic_mapping':serializable(self.products.get('diagnostic_handoff')),
            'search':serializable(outcome.as_reference()) if outcome else None,
            'coverage':serializable(coverage.as_reference()) if coverage else None,
            'status':'covered_draft' if coverage and coverage.assessment.result.outcome=='complete_draft' else 'pending_native_coverage',
            'release_authorized':False}
        self.products['wi_independent_gap']=report
        self.write('wi_independent_gap',report)
        self.record('wi_independent_gap','reported',native_status=report['status'],artifact='wi_independent_gap.json')

    def search_arguments(self):
        """Every proposed transition is dispatched through the existing coordinator."""
        search_config=self.inputs.get('search',{})
        if not search_config.get('execution'):
            raise MissingInput('Supply state-specific execution/environment input template for search; missing checks cannot pass')
        def prepare(journal,intent,proposed):
            owner=BY_ID['wi_execution']
            runtime={'journal':journal,'intent':intent,'proposed':proposed}
            _,request,_=self.request_for(owner,{'request':search_config['execution']},runtime)
            if search_config.get('starts'):
                from .state_motion_bridge import paths_from_starts
                module,start_request,kwargs=self.request_for(BY_ID['wi_start'],search_config['starts'],{**runtime,'execution':request})
                starts=module.generate_starts(start_request,**kwargs)
                paths=paths_from_starts(starts)
                request=request.validated_replace(environment=request.environment.validated_replace(path=paths.as_reference()))
                self.original_paths[request.fingerprint()]=paths
                self.write('starts-'+starts.fingerprint(),starts)
                self.record('wi_start','reported',native_status=starts.status)
            self.execution_requests[request.fingerprint()]=request
            return request
        return {'prepare':prepare,'specialists':self.specialist_dispatchers(),'alternative_handler':self.alternative_handler,
                'execution_observer':self.capture_execution}

    def specialist_dispatchers(self):
        specialists={}
        for check_owner,config in self.inputs.get('specialists',{}).items():
            target=config.get('owner')
            if target not in {'wi_motion','wi_state_motion','wi_state_support','wi_attach'}:
                raise ValueError('Specialist must use an existing native motion/support owner')
            def dispatch(execution,validation,check,config=config,target=target):
                runtime={'execution':execution,'validation':validation,'check':check,
                         'paths':self.original_paths.get(execution.fingerprint())}
                module,request,arguments=self.request_for(BY_ID[target],config['inputs'],runtime)
                arguments.update(self.specialist_arguments(target,request,config,runtime))
                result=getattr(module,BY_ID[target].method)(request,**arguments)
                # Exact native receipt only. The coordinator verifies its owner,
                # action, state, path, coverage, scope and dependencies again.
                receipt=getattr(result,'receipt',None)
                if receipt is None and hasattr(result,'assessment'):receipt=result.assessment.receipt
                if receipt is None:raise ValueError('Specialist did not return a native receipt')
                self.capture_original(execution,validation,check,target,config,result,receipt,request=request)
                self.record(target,'reported',native_status=receipt.outcome,issues=list(getattr(result,'limitations',())))
                return receipt
            specialists[check_owner]=dispatch
        return specialists

    def capture_execution(self,request,result):
        self.execution_results[(result.bundle.request.action,result.bundle.request.before_state)]=(request,result)
        self.write('execution-'+result.fingerprint(),result)

    def alternative_handler(self,question):
        from .cad_sequence_bridge import AlternativeResponse
        config=self.inputs.get('search',{}).get('alternatives',{}).get(question.owner_id)
        allowed={'joining_tooling','wi_geometry_actions','wi_start','wi_independent','wi_structural','wi_selection','wi_action_plan'}
        if config is None or question.owner_id not in allowed:
            return AlternativeResponse(record_id=question.record_id+':response',revision='1',request=question.as_reference(),
                status='unavailable',alternatives=(),evidence=(),explanation='No scoped input template supplied for the responsible native alternative owner.')
        owner=BY_ID[question.owner_id]
        execution=self.execution_results.get((question.action,question.before_state))
        module,request,kwargs=self.request_for(owner,config['inputs'],{'alternative':question,
            'execution_request':execution[0] if execution else None,'execution_result':execution[1] if execution else None})
        if owner.id=='wi_action_plan':
            current=self.products.get('wi_action_plan');journal=self.products.get('wi_state')
            if current is None or journal is None or journal.plan!=current or question.before_state!=journal.accepted.as_reference():
                raise ValueError('Action alternative requires the current catalogue and state')
            if question.action not in {a.as_reference() for a in current.catalogue.actions}:
                raise ValueError('Action alternative targets a stale action')
            if (request.geometry.request.connections.as_reference()!=current.connections
                    or request.joining.validation.as_reference()!=current.joining_validation
                    or request.model.inputs!=current.catalogue.model.inputs):
                raise ValueError('Action alternative changes the current source or joining evidence')
            if request.previous is not None and request.previous!=current:raise ValueError('Stale alternative catalogue history')
            request=request.validated_replace(previous=current)
        if owner.id=='joining_tooling':
            if question.kind!='tools' or any(j.access_scope is None or
                    (j.access_scope.action,j.access_scope.state)!=(question.action,question.before_state) for j in request.jobs):
                raise ValueError('Tool alternative request must bind the exact requested action/state')
            if execution:
                from .tooling_execution_bridge import access_feedback
                original=module.suggest_tools(request)
                combinations={c.as_reference():c for c in request.combinations}
                feedback=list(request.feedback)
                for job in original.jobs:
                    for candidate in job.candidates:
                        if candidate.access_request is not None and not any(f.request==candidate.access_request for f in feedback):
                            feedback.append(access_feedback(candidate.access_request,*execution,combinations[candidate.combination]))
                refs={r.record_id:r for r in request.context.dependencies}
                for f in feedback:
                    for ref in module.evidence_references(f):
                        if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Conflicting execution feedback evidence')
                        refs[ref.record_id]=ref
                request=request.validated_replace(feedback=tuple(feedback),context=request.context.validated_replace(dependencies=tuple(refs.values())))
        result=getattr(module,owner.method)(request,**kwargs)
        if owner.id=='joining_tooling':
            selected={c.combination for j in result.jobs for c in j.candidates if c.rank is not None}
            candidates=tuple(c for c in result.request.combinations if c.as_reference() in selected)
        else:candidates=public_path(result,config['candidate_path'])
        if not isinstance(candidates,(list,tuple)) or any(not isinstance(c,VersionedRecord) for c in candidates):
            raise ValueError('Alternative candidates must be original native versioned records')
        self.write('alternatives-'+result.fingerprint(),result)
        return AlternativeResponse(record_id=question.record_id+':response',revision='1',request=question.as_reference(),
            status='supplied' if candidates else 'unresolved',alternatives=tuple(c.as_reference() for c in candidates),
            evidence=(result.as_reference(),),explanation='Retained native candidates; selection requires the responsible planning revision and fresh checks.')

    def specialist_arguments(self,target,request,config,runtime):
        """Attach native geometry/support capabilities to exact-state bridges."""
        arguments={}
        if target not in {'wi_state_motion','wi_attach'}:return arguments
        if config.get('motion_engine'):
            def engine(motion,validation,check):
                data={**runtime,'motion':motion,'validation':validation,'check':check,'specialist_request':request}
                module,engine_request,kwargs=self.request_for(BY_ID['wi_motion'],config['motion_engine'],data)
                result=module.evaluate_motion(engine_request,**kwargs)
                self.write('motion-'+result.fingerprint(),result)
                return result.assessment
            arguments['engine']=engine
        if target=='wi_attach' and config.get('support'):
            def support(motion,validation,check):
                data={**runtime,'motion':motion,'validation':validation,'check':check,'specialist_request':request}
                module,support_request,kwargs=self.request_for(BY_ID['wi_state_support'],config['support'],data)
                result=module.check_support(support_request,**kwargs)
                self.write('support-'+result.fingerprint(),result)
                return result.receipt
            arguments['support']=support
        return arguments

    def capture_original(self,execution,validation,check,target,config,result,receipt,*,request=None):
        """Keep real specialist bytes; never reconstruct a passed report."""
        from .native_validation_evidence import OriginalPayload
        raw=canonical_json_bytes(serializable(result)).decode('utf-8')
        digest=sha256(raw.encode()).hexdigest()
        (self.directory/('specialist-'+digest+'.json')).write_text(raw,encoding='utf-8')
        kinds={'wi_motion':'motion_result','wi_state_support':'support_result','wi_attach':'mounting_result','wi_state_motion':'installation_result'}
        assessment=getattr(result,'assessment',None)
        selected=next((a for a in getattr(result,'attempts',()) if a.candidate==result.selected_path and a.status=='passed'),None)
        if selected is not None:assessment=selected.assessment
        method=assessment.engine_revision if assessment is not None else VersionedRecord(
            record_id=target,revision=importlib.import_module(BY_ID[target].module).owner_stamp()).as_reference()
        data=dict(dependencies=validation.environment,
            tested_segments=assessment.assessed_segments if assessment else receipt.scope.path_segments,
            tested_phases=assessment.assessed_phases if assessment else receipt.scope.phases,
            geometry_basis=receipt.scope.geometry_basis,clearance_basis=(),applicability_evidence=(),
            limitations=tuple(getattr(result,'limitations',())))
        if request is not None:
            clearance=getattr(request,'clearance_policy',None)
            if clearance is not None:data['clearance_basis']=clearance
            elif hasattr(request,'policy'):data['clearance_basis']=(request.policy.as_reference(),)
            paths=getattr(request,'paths',None)
            if paths is not None:
                key=execution.fingerprint()
                previous=self.original_paths.get(key)
                if previous is not None and previous!=paths:raise ValueError('Specialists returned conflicting exact-state paths')
                self.original_paths[key]=paths
                motions=tuple(a.motion for a in getattr(result,'attempts',()) if a.motion is not None)
                if hasattr(request,'motion'):motions=(*motions,request.motion)
                saved=self.original_motions.setdefault(key,{})
                for motion in motions:saved[motion.fingerprint()]=motion
        metadata=self.resolve(config.get('verification',{}),{'execution':execution,'validation':validation,'check':check,'result':result})
        # Caller can declare scope metadata, never replace authoritative bytes,
        # method, receipt or their identities.
        reserved={'record_id','revision','receipt','method','payload_utf8','payload_sha256','payload_kind'}
        if set(metadata)&reserved:raise ValueError('Verification input cannot override original specialist payload fields')
        data.update(metadata)
        original=OriginalPayload(record_id='specialist:'+digest,revision='1',receipt=receipt,method=method,
            payload_utf8=raw,payload_sha256=digest,payload_kind=kinds[target],**data)
        self.original_payloads.setdefault(execution.fingerprint(),[]).append(original)

    def finish_search(self,request,result):
        from . import native_validation_evidence as native
        outcome,audits=result
        from .assembly_sequence_planner import save_checkpoint
        save_checkpoint(self.directory/'search-checkpoint.json',outcome.snapshot)
        self.write('wi_execution',audits)
        self.record('wi_execution','reported',native_status='audited',artifact='wi_execution.json',
            execution_count=len(audits))
        self.products['search_outcome']=outcome
        self.write('wi_sequence',outcome)
        self.record('wi_sequence','reported',native_status=outcome.quality,artifact='wi_sequence.json',issues=list(outcome.limitations))
        if outcome.incumbent:
            matches=[b.journal for b in outcome.snapshot.complete if b.journal.accepted.as_reference()==outcome.incumbent.final_state]
            if len(matches)!=1:raise ValueError('Selected candidate lacks a unique original state-owner journal')
            self.products['selected_journal']=matches[0]
            self.write('selected-journal',matches[0])
        verified=list(getattr(self,'resumed_evidence',()))
        for key,execution in self.execution_requests.items():
            # Optional path/motion bindings are resolved from this exact execution.
            supplied=self.inputs.get('search',{}).get('verification',{})
            extra=self.resolve(supplied,{'execution':execution})
            if set(extra)-{'paths','motions'}:raise ValueError('Search verification accepts paths and motions only')
            if key in self.original_paths:extra.setdefault('paths',self.original_paths[key])
            if key in self.original_motions:extra.setdefault('motions',tuple(self.original_motions[key].values()))
            checked=native.verify_evidence(native.VerificationRequest(record_id='verification:'+key,revision='1',
                execution=execution,payloads=tuple(self.original_payloads.get(key,())),owner_sha256=native.owner_stamp(),**extra))
            verified.append(checked)
        verified=list({v.fingerprint():v for v in verified}.values())
        self.products['verified_evidence']=tuple(verified)
        self.write('wi_native',verified)
        self.record('wi_native','reported',native_status='verified' if verified and all(e.status=='verified' for e in verified) else 'incomplete',
            artifact='wi_native.json')

    def load_search_evidence(self,path,plan,allowed):
        from . import native_validation_evidence as native
        values=json.loads(Path(path).read_text(encoding='utf-8'))
        if not isinstance(values,list):raise ValueError('Search evidence checkpoint must contain original verification records')
        result=[]
        for value in values:
            record=native.VerificationResult.model_validate(value)
            if record.request.execution.journal.plan!=plan:raise ValueError('Search evidence has a stale canonical plan')
            if native.verify_evidence(record.request)!=record:raise ValueError('Search evidence differs from original owner verification')
            if allowed.get(record.bundle.request.as_reference())==record.bundle.receipts:result.append(record)
        return tuple(result)

    def run(self):
        self.prepare()
        # Source analyses are independent intake work. Planning itself is
        # dispatched by plan -> cad_entry, not a precomputed flat owner loop.
        for identity in ('cad_task_mates','cad_task_fasteners','cad_task_properties','cad_task_fastener_locations'):
            self.ensure(identity)
        self.refresh_coverage()
        workflow=self.publish_workflow()
        rendered=self.products.get('wi_generate')
        for owner in OWNERS:
            if owner.id not in {s['owner'] for s in self.stages}:
                if owner.id in {'wi_auto','wi_action_motion'} and owner.id not in self.inputs.get('owners',{}):
                    self.record(owner.id,'not_requested',issues=['Optional scoped diagnostic.'])
                else:self.record(owner.id,'waiting_for_upstream',missing=['Coordinator prerequisite or required engineering input is unresolved'])
        successful=workflow.output_scope.requested_completion=='complete'
        draft_available=rendered is not None and rendered.produced_profile=='validated_planning_draft'
        if rendered is not None and rendered.request.handoff.recipe.origin!='validated_plan':
            raise ValueError('Automatic workflow cannot use a manual recipe as its completed output')
        if draft_available:
            (self.directory/'instructions.html').write_text(rendered.html,encoding='utf-8')
            (self.directory/'instructions.json').write_text(rendered.instruction_json,encoding='utf-8')
        latest={s['owner']:s for s in self.stages}
        report={'schema_version':'native-workflow-run/1','run_id':self.run_id,
            'status':'validated_planning_draft' if successful else 'draft_pending_checks' if draft_available else 'needs_information',
            'stages':list(latest.values()),'release_authorized':False,'review_status':'pending',
            'source_sha256':sha256(self.source.read_bytes()).hexdigest(),
            'coordinator_scope':workflow.output_scope.model_dump(mode='json'),
            'information':[exchange.model_dump(mode='json') for exchange in workflow.information],
            'missing':[r for r in latest.values() if r['status'] in {'needs_information','failed'} or (r['owner']=='wi_plan' and r.get('issues'))],
            'artifact':'instructions.html' if draft_available else None}
        from .workflow_bindings import connection_manifest
        self.write('workflow-connections',connection_manifest(self))
        self.write('workflow-status',report)
        return report

    def operation_binding(self):
        return self.context_binding('ops_context')

    def context_binding(self, owner_id):
        """Route supplied operation facts through the invocation-aware owner.

        Context boundaries are separate calls, not cached normalization results.
        Source owners still supply declarations; this transport infers no tasks.
        """
        module=importlib.import_module(BY_ID[owner_id].module)
        bindings={
            'ops_context':('bind_operation_context','OperationContextResult'),
            'workplace_context':('bind_workplace_context','WorkplaceContextResult'),
            'handling_context':('bind_handling_context','HandlingContextResult'),
            'safety_sources':('bind_safety_rule_registry','RegistrySnapshot'),
            'cad_osha':('bind_safety_applicability','SafetyResult'),
        }
        method,result_type=bindings[owner_id]
        from . import plan

        def project(invocation):
            self.products['workflow_context']=invocation.call.context
            given=self.inputs.get('owners',{}).get(owner_id,{})
            if given.get('arguments'):
                raise ValueError('Operation normalization accepts a request only')
            data=dict(given.get('request',{}))
            if owner_id=='ops_context' and 'inputs' not in data and 'declarations' not in data:
                from .operation_source_bridge import project_operations
                catalogue=None
                for dependency in invocation.call.dependencies:
                    if dependency.catalogue is not None:catalogue=dependency.catalogue
                    elif dependency.recipe is not None:catalogue=dependency.recipe.catalogue
                joining=self.products.get('wi_reviewed_joining')
                projected=project_operations(context=invocation.call.context,catalogue=catalogue,
                    joining=joining,joining_request=joining.request if joining else None,
                    invocation=invocation.call.as_reference())
                data={**projected.model_dump(mode='json'),**data}
            data.setdefault('context',invocation.call.context)
            data.setdefault('invocation',invocation.call.as_reference())
            _,request,_=self.request_for(BY_ID[owner_id],{**given,'request':data})
            if owner_id=='handling_context' and 'joining_tooling' in self.products:
                from .handling_tooling_bridge import consume_tooling
                tooling=self.products['joining_tooling']
                self.write('handling_context-tooling',consume_tooling(request,tooling,tooling.request))
            return request

        binding=getattr(module,method)(project,projection_revision=sha256(Path(__file__).read_bytes()).hexdigest())

        def run_once(invocation):
            # A failed refresh must not leave a previously ready product available.
            self.products.pop(owner_id,None)
            self.products['requests'].pop(owner_id,None)
            self.invalidate_consumers(owner_id)
            try:
                response=binding.run(invocation)
            except (ValueError,KeyError,TypeError) as exc:
                self.record(owner_id,'needs_information',issues=[str(exc)])
                if self.await_answers:return None
                raise
            if response.result.payloads:
                result=getattr(module,result_type).model_validate_json(response.result.payloads[0].data_json)
                self.products[owner_id]=result
                self.products['requests'][owner_id]=result.request
                self.write(owner_id,result)
                self.record(owner_id,'reported',native_status=result.status,artifact=owner_id+'.json')
            elif response.result.outcome=='needs_information':
                self.record(owner_id,'needs_information',issues=[f.message for f in response.result.findings])
            return response

        def run(invocation):
            return self.retry_with_answers(owner_id,lambda:run_once(invocation))
        return plan.OwnerBinding(binding.implementation_revision,run)

    def publish_workflow(self):
        """Use the frozen instruction coordinator and RunStore publication gate.

        These bindings dispatch live native products on demand. They never
        create test receipts, accept reviews or mark a context ready by presence.
        """
        from . import plan
        from .workflow_bindings import CadBindings
        workflow_request=plan.WorkflowRequest(record_id='workflow-envelope:'+self.run_id,revision='1',
            instruction=self.products['instruction'],settings=self.products['settings'].request,
            evidence=(self.products['input_record'].as_reference(),self.products['cad_configuration'].as_reference(),*self.declared_evidence),
            quantity_bases=self.products['parse'].bases if 'parse' in self.products else ())
        self.write('wi_plan-request',workflow_request)
        def payload(product,call):
            value=getattr(product,'result',product)
            return plan.OwnerPayload(record_id='payload:'+call.record_id,revision='1',
                owner_schema=getattr(value,'schema_version',type(value).__name__),
                data_json=canonical_json_bytes(serializable(value)).decode('utf-8'),evidence=(value.as_reference(),))
        def run(invocation):
            call=invocation.call;owner=call.owner_id
            products={};artifacts={};ready=False
            self.products['workflow_context']=call.context
            self.products['workflow_requirements']=call.requirements
            if owner in BY_ID and not (owner=='wi_search_bridge' and 'parse' not in self.products):self.ensure(owner)
            canonical=self.products.get('wi_action_plan')
            actual=self.products.get(owner)
            if owner=='parse' and actual is not None:
                ready=not actual.issues;products['bom']=actual
            elif owner in plan.CONTEXT_OWNERS and actual is not None:
                expected={'ops_context':'normalized','workplace_context':'normalized','handling_context':'normalized',
                          'safety_sources':'reviewed_snapshot','cad_osha':'evaluated'}[owner]
                ready=actual.status==expected
                products.update(context_ready=ready,payloads=(payload(actual,call),))
            elif owner=='wi_search_bridge' and canonical is not None:
                ready=True;products['catalogue']=canonical.catalogue
            elif owner=='wi_execution' and self.products.get('search_outcome') is not None:
                outcome=self.products['search_outcome'];candidate=outcome.incumbent
                journal=self.products.get('selected_journal')
                ready=candidate is not None and journal is not None
                products.update(catalogue=canonical.catalogue,candidate=candidate,
                    validation_bundles=tuple(e.packet.validation for e in journal.events if e.outcome.outcome=='accepted' and e.packet.validation) if journal else (),
                    payloads=(payload(outcome,call),))
            elif owner=='wi_review' and actual is not None:
                ready=actual.assessment.result.outcome=='complete_draft'
                products.update(coverage=actual.assessment,requirements_complete=ready)
            elif owner=='wi_output' and actual is not None:
                ready=actual.status=='prepared_draft';products.update(content_ready=ready,payloads=(payload(actual,call),))
            elif owner=='wi_adapter' and actual is not None:
                ready=actual.handoff is not None;products['recipe']=actual.handoff
            elif owner=='wi_illustrations' and actual is not None:
                ready=actual.manifest.status=='ready';products['illustrations']=actual.manifest
                products['artifacts']=tuple(i.asset.artifact for i in actual.images)
                artifacts={i.asset.artifact.artifact_id:i.svg.encode('utf-8') for i in actual.images}
            elif owner=='wi_generate' and actual is not None:
                ready=actual.produced_profile=='validated_planning_draft';products['package']=actual.package
                products['artifacts']=tuple(p.artifact for p in actual.package.pages)
                artifacts={p.artifact.artifact_id:actual.html.encode('utf-8') for p in actual.package.pages}
            elif owner=='wi_decisions':
                from .workflow_bindings import review_products
                products,ready=review_products(self,call)
            result=plan.OwnerResult(record_id='bound:'+call.record_id,revision='1',owner_id=owner,
                operation=call.operation,call=call.as_reference(),context=call.context,
                outcome='succeeded' if ready else 'needs_information',**products)
            return plan.OwnerResponse(result,artifacts)
        names=(*plan.CONTEXT_OWNERS,'wi_search_bridge','wi_execution','wi_review','wi_output','wi_adapter','wi_illustrations','wi_generate','wi_decisions')
        bindings={name:plan.OwnerBinding(sha256(Path(__file__).read_bytes()).hexdigest(),run) for name in (*names,'parse')}
        bindings['ops_context']=self.operation_binding()
        bindings['workplace_context']=self.context_binding('workplace_context')
        bindings['handling_context']=self.context_binding('handling_context')
        bindings['safety_sources']=self.context_binding('safety_sources')
        bindings['cad_osha']=self.context_binding('cad_osha')
        bindings['wi_cad_entry']=CadBindings(self,self.products['cad_configuration']).bind()
        result=plan.plan_instructions(workflow_request,services=plan.WorkflowServices(bindings))
        from .cad_entry import CadReport, VERSION as CAD_VERSION
        for stage in result.stages:
            if stage.owner_id=='wi_cad_entry' and stage.result:
                for item in stage.result.payloads:
                    if item.owner_schema==CAD_VERSION:
                        report=CadReport.model_validate_json(item.data_json)
                        self.write('wi_cad_entry',report)
                        self.record('wi_cad_entry','reported',native_status=report.outcome,
                            artifact='wi_cad_entry.json',issues=[f.message for f in report.findings if f.blocking])
        self.write('wi_plan',result)
        self.record('wi_plan','reported',native_status=result.output_scope.produced_profile,
            issues=[i.message for i in result.issues if i.blocking],artifact='wi_plan.json')
        self.record('wi_run_records','reported',native_status=result.output_scope.publication,
            artifact='wi_plan.json',connections_artifact='workflow-connections.json')
        return result


def schemas():
    result={owner.id:{'module':owner.module,'method':owner.method,'dependencies':list(owner.dependencies),
        'system_fields':[key for key,_ in owner.defaults]+(['queries'] if owner.id=='wi_interfaces' else []),
        'request_schema':getattr(importlib.import_module(owner.module),owner.request).model_json_schema() if owner.request else None}
        for owner in OWNERS}
    from .assembly_contracts import RecipeHandoff
    result['wi_reviewed_joining']['authored_recipe_input_schema']=RecipeHandoff.model_json_schema()
    from .prerequisite_source_bridge import RuleMapping
    result['wi_precedence']['source_mapping_schema']=RuleMapping.model_json_schema()
    from .assembly_state import PlanningState
    for identity in ('cad_osha','handling_context'):
        result[identity]['planning_state_schema']=PlanningState.model_json_schema()
    return result
