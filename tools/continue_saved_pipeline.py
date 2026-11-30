"""Continue native downstream gates using retained CAD, with an honest draft fallback."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
from work_instruction.saved_report_continuation import restore
from work_instruction.review_declarations import ReviewDeclarations
from work_instruction.review_draft import publish_review


def continue_pipeline(directory, output, declaration_path, confirmation_path=None):
    declaration = ReviewDeclarations.model_validate_json(declaration_path.read_bytes())
    session = restore(directory, output, progress=lambda r: print(r['owner']+': '+r['status'], flush=True))
    session.write('user-declarations', declaration)
    # The declaration is intentionally unscoped. Do not forge joint IDs or
    # WPS applicability to satisfy a production validation gate.
    failure = None
    try:
        if confirmation_path:
            from work_instruction.assembly_contracts import VersionedRecord, SourceRecord, SourceBinding
            from work_instruction.confirmed_bom_mapping import confirmed_name_mappings
            from work_instruction.cad_bom_matcher import build_matching
            raw = confirmation_path.read_bytes()
            confirmation = json.loads(raw)
            source = session.products['source'].source
            bom = session.products['parse'].source
            if confirmation['cad_sha256'] != source.content_sha256 or confirmation['bom_sha256'] != bom.content_sha256:
                raise ValueError('Confirmation belongs to other CAD/BOM sources')
            if confirmation['occurrence_count'] != len(session.products['cad_structure'].result.structure.occurrences):
                raise ValueError('Confirmation population differs')
            captured = output/'mapping-confirmation.json';captured.write_bytes(raw)
            digest = sha256(raw).hexdigest()
            evidence = VersionedRecord(record_id='user-mapping-confirmation', revision=digest)
            parent = session.products['plan_matcher']
            associations, quantities = confirmed_name_mappings(parent.result.request, evidence.as_reference())
            supplied = SourceRecord(source_id='user-mapping-confirmation', revision=digest, kind='prepared_input',
                declared_format='user-confirmation/1', location=str(captured.resolve()), availability='available', content_sha256=digest)
            session.products['sources'] = (*session.products['sources'], supplied)
            session.declared_evidence = (*session.declared_evidence, evidence.as_reference(),
                *(r.as_reference() for r in (*associations, *quantities)))
            context = session.context()
            context = context.validated_replace(dependencies=tuple(r for r in context.dependencies
                if r.record_id not in {parent.result.record_id, session.products['cad_coverage'].result.record_id}))
            request = parent.result.request.validated_replace(revision=digest, context=context,
                associations=associations, quantity_scopes=quantities)
            session.record('plan_matcher', 'running')
            matched = build_matching(request, parent.structure, parent.metadata, parent.bom_originals)
            session.products['plan_matcher'] = matched
            session.products['requests']['plan_matcher'] = request
            session.write('plan_matcher', matched)
            session.record('plan_matcher', 'reported', artifact='plan_matcher.json')
        saved_scene = output/'wi_scene.json'
        if saved_scene.is_file():
            from work_instruction.assembly_scene_adapter import SceneResult, ScenePackage, SceneRuntime, engine_stamp
            scene = SceneResult.model_validate_json(saved_scene.read_bytes())
            if (scene.request.engine == engine_stamp()
                    and scene.request.catalog == session.products['cad_task_parts'].result
                    and scene.request.matching == session.products['plan_matcher'].result):
                session.products['wi_scene'] = ScenePackage(scene, SceneRuntime(session.products['cad_task_parts'], session.products['plan_matcher']))
                session.products['requests']['wi_scene'] = scene.request
                session.record('wi_scene', 'retained', artifact='wi_scene.json')
        session.ensure('wi_scene')
        # Reuse only the checked scene's exact connection and proposal reports.
        from work_instruction.assembly_interfaces import ConnectionResult
        from work_instruction.assembly_joining_proposals import JoiningResult
        for name, model, parent_name, field in (
            ('wi_interfaces', ConnectionResult, 'wi_scene', 'scene'),
            ('wi_proposals', JoiningResult, 'wi_interfaces', 'connections')):
            path = output/(name+'.json')
            if path.is_file() and parent_name in session.products:
                value = model.model_validate_json(path.read_bytes())
                parent = session.products[parent_name]
                parent = getattr(parent, 'result', parent)
                if getattr(value.request, field) == parent:
                    session.products[name] = value
                    session.products['requests'][name] = value.request
                    session.record(name, 'retained', artifact=name+'.json')
            session.ensure(name)
        # Evaluate the downstream native dependency gates even if the original
        # publication coordinator was interrupted without a resumable receipt.
        session.ensure('wi_generate')
        session.ensure('wi_auto')
        if 'wi_generate' in session.products:
            workflow = session.publish_workflow()
            scope = workflow.output_scope.model_dump(mode='json')
        else:
            scope = {'requested_completion': 'blocked_by_native_prerequisites',
                'publication': 'not_attempted', 'produced_profile': None}
    except (ValueError, KeyError, TypeError) as exc:
        failure = str(exc)
        scope = None
    latest = {r['owner']: r for r in session.stages}
    report = {'schema_version': 'saved-pipeline-continuation/1', 'cad_restarted': False,
        'source_directory': str(directory.resolve()), 'stages': list(latest.values()),
        'coordinator_scope': scope, 'error': failure, 'release_authorized': False,
        'user_declaration': declaration.as_reference().model_dump(mode='json'),
        'joining_scope': 'Assembly declaration only; joint locations and procedure unresolved',
        'blank_fields': ['tooling', 'support', 'safety'],
        'blank_fields_status': 'deferred_by_user_not_validated'}
    session.write('continuation-result', report)
    from work_instruction.workflow_bindings import connection_manifest
    session.write('workflow-connections', connection_manifest(session))
    proposal = output/'wi_auto.json'
    if not proposal.is_file():proposal = directory/'wi_auto.json'
    data = publish_review(proposal, output, 'Conveyor assembly — welding review draft', declarations=declaration)
    report['output_profile'] = data['profile']
    report['steps'] = len(data['steps'])
    report['proposal_reused'] = proposal.parent == directory
    report['production_pipeline_complete'] = False
    report['validated_instruction_renderer_used'] = 'wi_generate' in session.products
    report['status'] = 'draft_pending_checks'
    report['worker_active'] = False
    session.write('continuation-result', report)
    session.write('workflow-status', {'schema_version': 'native-workflow-run/1',
        'run_id': session.run_id, 'status': 'draft_pending_checks', 'stages': report['stages'],
        'artifact': 'instructions.html', 'output_profile': data['profile'],
        'worker_active': False, 'production_pipeline_complete': False, 'release_authorized': False})
    print(json.dumps({'steps': report['steps'], 'scope': scope, 'error': failure, 'output': str(output/'instructions.html')}), flush=True)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('declaration', type=Path)
    parser.add_argument('--confirmation', type=Path)
    args = parser.parse_args()
    continue_pipeline(args.directory, args.output, args.declaration, args.confirmation)
