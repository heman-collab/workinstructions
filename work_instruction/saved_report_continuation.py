"""Restore retained source packages for a bounded downstream continuation.

This is not a deserialization of live CAD handles. Downstream owners still
validate their parents and materialize geometry through their native APIs.
Original reports are read-only; continuation reports go to a separate folder.
"""
import json
from hashlib import sha256
from pathlib import Path

from .workflow_runtime import NativeRun


def retained_originals(directory, sources):
    originals = {}
    for source in sources:
        path = Path(source.location).resolve()
        if not path.is_relative_to(directory):
            raise ValueError('Retained input source is outside the original run')
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != source.content_sha256:
            raise ValueError('Retained input bytes changed: '+source.source_id)
        originals[source.source_id] = raw
    return originals


class SavedReportRun(NativeRun):
    def prepare(self):
        raise RuntimeError('A saved-report continuation must not restart intake')

    def refresh_coverage(self):
        # This continuation does not change or rerun source analyses. The scene
        # owner checks this immutable summary and its original parent closure.
        if 'cad_coverage' not in self.products:
            raise ValueError('Retained coverage is required; do not synthesize it')


def restore(directory, output, progress=None):
    import cad_intake_validation as intake
    import cad_format_adapters as adapters
    import cad_assembly_structure as structure
    import cad_metadata_pmi as metadata
    import cad_part_catalog as catalog
    import cad_feature_recognition as features
    import cad_mating_analysis as mates
    import cad_fastener_recognition as fasteners
    import cad_physical_properties as properties
    import cad_fastener_locations as locations
    import cad_interpretation_coverage as coverage
    from . import plan, cad_bom_matcher as matching
    from .assembly_contracts import InstructionRequest, VersionedRecord
    from .step_runtime import StepPreparation

    directory, output = Path(directory).resolve(), Path(output).resolve()
    if output == directory:
        raise ValueError('Continuation must preserve original reports in a separate directory')
    retained = {}
    def read(name, model):
        raw = (directory/(name+'.json')).read_bytes()
        retained[name] = sha256(raw).hexdigest()
        return model.model_validate_json(raw)

    inputs = json.loads((directory/'workflow-inputs.json').read_bytes())
    session = SavedReportRun(directory/'source.step', output, inputs, progress=progress)
    session.run_id = directory.name
    p = session.products
    instruction = read('instruction-request', InstructionRequest)
    originals = retained_originals(directory, instruction.inputs.sources)
    cad = {'cad': originals['cad']}
    p['cad_intake_validation'] = intake.PreservedIntake(read('cad_intake_validation', intake.IntakeResult), cad)
    p['cad_native_adapter'] = adapters.AdaptedPackage(read('cad_native_adapter', adapters.AdapterResult), cad, {'captured-step': originals['cad']})
    p['cad_structure'] = structure.StructuredAssembly(read('cad_structure', structure.StructureResult), p['cad_native_adapter'])
    p['cad_metadata'] = metadata.MetadataPackage(read('cad_metadata', metadata.MetadataResult), p['cad_native_adapter'])
    p['cad_task_parts'] = catalog.CatalogPackage(read('cad_task_parts', catalog.CatalogResult), p['cad_structure'], p['cad_metadata'], {})
    p['cad_task_features'] = features.FeaturePackage(read('cad_task_features', features.FeatureResult), p['cad_task_parts'])
    for name, module, result_type, package_type in (
        ('cad_task_mates', mates, 'MatingResult', 'MatingPackage'),
        ('cad_task_fasteners', fasteners, 'FastenerResult', 'FastenerPackage'),
        ('cad_task_properties', properties, 'PropertyResult', 'PropertyPackage')):
        p[name] = getattr(module, package_type)(read(name, getattr(module, result_type)), p['cad_task_features'], p['cad_metadata'])
    p['cad_task_fastener_locations'] = locations.LocationPackage(read('cad_task_fastener_locations', locations.LocationResult), p['cad_task_fasteners'], p['cad_task_mates'])
    p['cad_coverage'] = coverage.CoveragePackage(read('cad_coverage', coverage.CoverageResult), coverage.CoverageRuntime(tuple(v for k,v in p.items() if k.startswith('cad_'))))
    p['parse'] = read('parse', plan.BomPreparation)
    p['bom_originals'] = {'bom': originals['bom']}
    p['plan_matcher'] = matching.MatchingPackage(read('plan_matcher', matching.MatchingResult), p['cad_structure'], p['cad_metadata'], p['bom_originals'])
    interpretation = json.loads((directory/'cad-interpretation.json').read_bytes())
    cad_source = next(s for s in instruction.inputs.sources if s.source_id == 'cad')
    if interpretation['source']['sha256'] != cad_source.content_sha256:
        raise ValueError('Interpreter report belongs to another CAD source')
    context = p['cad_task_parts'].result.request.current_context
    placements = p['cad_task_features'].result.request.placements
    p['source'] = StepPreparation(context, cad_source, interpretation, p['cad_intake_validation'], p['cad_native_adapter'], p['cad_structure'], p['cad_metadata'], p['cad_task_parts'], p['cad_task_features'], p['cad_coverage'], placements)
    p.update(sources=instruction.inputs.sources, placements=placements, instruction=instruction,
        input_record=VersionedRecord(record_id='workflow-inputs:'+directory.name,
            revision=sha256(originals['engineering-inputs']).hexdigest()))
    from .planning_settings import SettingsSnapshot
    p['settings'] = read('wi_settings', SettingsSnapshot)
    if p['settings'] != session.settings_snapshot:
        raise ValueError('Settings no longer resolve to the retained snapshot')
    from .cad_entry import CadConfiguration
    p['cad_configuration'] = read('cad-configuration', CadConfiguration)
    import operation_context
    p['ops_context'] = read('ops_context', operation_context.OperationContextResult)
    for name, value in tuple(p.items()):
        native = getattr(value, 'result', value)
        if hasattr(native, 'request'):p['requests'][name] = native.request
    session.stages = [{'owner': name, 'status': 'retained', 'artifact': str(directory/(name+'.json'))} for name in retained]
    session.write('retained-report-manifest', {'source_directory': str(directory), 'sha256': retained,
        'cad_restarted': False, 'validation': 'Typed snapshots; native downstream owners retain their validation gates'})
    return session
