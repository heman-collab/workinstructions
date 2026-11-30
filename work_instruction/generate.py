"""Program 29: printable HTML/JSON presentation and revision-bound integrity.

Rendering cannot clear engineering blockers, pending review, or future execution
obligations. PDF export and automatic visual inspection are not claimed.
"""
from __future__ import annotations
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from typing import Literal
from pydantic import field_validator, model_validator
from . import assembly_recipe_adapter as adapter, cad_instruction_output as content
from . import cad_instruction_illustrations as illustrations
from . import assembly_review as review
from . import manual_assembly_adapter as manual_adapter
from .assembly_contracts import (ArtifactReference, DocumentIntegrityCheck, DocumentIntegrityReport,
    IllustrationManifest, InstructionPackage, InstructionPage, RecipeHandoff, RecordReference,
    RequirementRecord, VersionedRecord)
from .assembly_precedence import NormalizedConstraint
from .contract_core import ContractModel, Sha256, Text, canonical_json_bytes, unique

OWNER_ID = 'wi_generate'


def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()


class RenderRequest(VersionedRecord):
    handoff: RecipeHandoff
    conversion: adapter.RecipeResult | None = None
    declarations: tuple[content.ContentDeclaration, ...]
    future_requirements: tuple[RequirementRecord, ...] = ()
    future_constraints: tuple[NormalizedConstraint, ...] = ()
    manifest: IllustrationManifest
    images: tuple[illustrations.SvgAsset, ...]
    illustration_result: illustrations.IllustrationBuildResult | None = None
    asset_declarations: tuple[illustrations.AssetDeclaration, ...]
    review_snapshot: review.ReviewSnapshot | None = None
    review_log: review.ReviewLog | None = None
    inspections: tuple[VisualInspection, ...] = ()
    title: Text
    html_location: Literal['instructions.html','09_work_instructions.html'] = 'instructions.html'
    owner_sha256: Sha256

    @field_validator('conversion', mode='wrap')
    @classmethod
    def exact_conversion(cls, value, handler):
        return None if value is None else adapter.verified_recipe(value)

    @field_validator('illustration_result', mode='wrap')
    @classmethod
    def exact_images(cls, value, handler):
        return None if value is None else illustrations.verified_illustrations(value)

    @model_validator(mode='after')
    def bindings(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale renderer owner')
        recipe = self.handoff.recipe
        unique((a.step_id for a in self.asset_declarations), 'page asset declarations')
        if {a.step_id for a in self.asset_declarations} != {s.step_id for s in recipe.steps}:
            raise ValueError('Every rendered step requires an explicit required/optional asset declaration')
        if (self.review_snapshot is None) != (self.review_log is None):
            raise ValueError('Supplied reviews require their exact review snapshot')
        self.manifest.assert_recipe(recipe)
        unique((i.asset.record_id for i in self.images), 'image bytes')
        if any(i.asset not in self.manifest.assets for i in self.images):
            raise ValueError('Image bytes belong to another manifest')
        unique(((d.action,d.category) for d in self.declarations), 'rendered content categories')
        if any(d.action not in {a.as_reference() for a in recipe.actions} for d in self.declarations):
            raise ValueError('Rendered content targets another action revision')
        if recipe.origin == 'validated_plan':
            if self.conversion is None or self.conversion.handoff != self.handoff:
                raise ValueError('Automatic pages require exact owner-verified recipe conversion')
            covered = self.conversion.request.content.request.coverage
            expected = self.conversion.request.content.request.declarations
            if self.declarations != expected or self.future_requirements != covered.future_obligations or self.future_constraints != covered.future_constraints:
                raise ValueError('Pages cannot omit/change sourced content or future conditions')
            if self.illustration_result is None or self.illustration_result.request.recipe != self.conversion:
                raise ValueError('Automatic pages require current source-bound illustration result')
        elif self.conversion is not None:
            raise ValueError('Manual pages cannot borrow automatic coverage')
        elif recipe.origin == 'manual_worksheet':
            native=manual_adapter.verified_handoff(self.handoff)
            if self.declarations != native.request.graph.document.declarations:
                raise ValueError('Manual pages cannot omit/change owner-verified sourced content declarations')
        if self.illustration_result is not None and (self.illustration_result.manifest != self.manifest or self.illustration_result.images != self.images):
            raise ValueError('Illustration manifest/bytes differ from owner result')
        if self.illustration_result is not None and self.asset_declarations != self.illustration_result.request.assets:
            raise ValueError('Renderer cannot change required/optional illustration scope')
        return self


class VisualInspection(VersionedRecord):
    page: RecordReference
    artifact: ArtifactReference
    manifest: RecordReference
    mode: Literal['screen', 'print']
    layout: Literal['passed', 'failed']
    callouts: Literal['passed', 'failed', 'not_applicable']
    inspector: Text
    evidence: tuple[RecordReference, ...]
    explanation: Text
    authority: Literal['supplied_inspection_not_authenticated_release'] = 'supplied_inspection_not_authenticated_release'

    @model_validator(mode='after')
    def evidence_present(self):
        if not self.evidence: raise ValueError('Actual output inspection requires recorded evidence')
        return self


class RenderResult(VersionedRecord):
    request: RenderRequest
    package: InstructionPackage
    html: Text
    instruction_json: Text
    diagnostics: tuple[Text, ...]
    requested_profile: Literal['validated_planning_draft', 'authored_manual_draft']
    produced_profile: Literal['validated_planning_draft', 'authored_manual_draft', 'diagnostic']
    review_status: Literal['pending', 'accepted', 'changes_requested', 'rejected', 'stale', 'mixed'] = 'pending'
    review_scopes: tuple[tuple[Literal['engineering','content','visual'], Text], ...] = ()
    publication: Literal['not_published'] = 'not_published'
    release_authorized: Literal[False] = False

    @model_validator(mode='after')
    def bytes_match(self):
        if len(self.package.pages)!=1: raise ValueError('HTML renderer has one logical document page')
        self.package.pages[0].artifact.assert_bytes(self.html.encode('utf-8'))
        return self


def _json(value):
    return json.dumps(value.model_dump(mode='json') if hasattr(value,'model_dump') else value,
        ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)


def _pre(value): return '<pre>'+escape(_json(value))+'</pre>'


def _audit(value):
    return '<details class="audit"><summary>Exact source record (also retained in companion JSON)</summary>'+_pre(value)+'</details>'


def _table(headers, rows):
    return '<table><thead><tr>'+''.join('<th>'+escape(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(
        '<tr>'+''.join('<td>'+escape(str(cell))+'</td>' for cell in row)+'</tr>' for row in rows)+'</tbody></table>'


def _references(refs):
    return '; '.join(r.record_id+' @ '+r.revision for r in refs) or 'None supplied'


def _action_summary(action, planning_receipts):
    rows=[('Method',action.method or 'See sourced method declaration'),('Dependencies',', '.join(action.depends_on) or 'None'),
        ('Joints',', '.join(action.joint_ids) or 'None'),('Units/groups',', '.join(action.group_ids) or 'None'),
        ('Tooling packages',_references(action.tools)),('Safety requirements',_references(action.safety_requirements)),
        ('Source evidence',_references(action.evidence))]
    html=_table(('Engineering field','Supplied value'),rows)
    if action.occurrences:
        html+='<h3>Physical parts</h3>'+_table(('Occurrence','Role','Quantity (physical occurrences)'),
            ((o.occurrence_id,o.role,o.quantity) for o in action.occurrences))
    if action.parameters:
        html+='<h3>Settings and units</h3>'+_table(('Parameter','Value and unit','Source'),
            ((p.name,json.dumps(p.value.model_dump(mode='json'),ensure_ascii=False),_references(p.sources)) for p in action.parameters))
    conditions=(*action.preconditions,*action.completion_conditions)
    if conditions:
        passed={r.condition_id for r in planning_receipts if r.action==action.as_reference()}
        html+='<h3>Prerequisites and acceptance criteria</h3>'+_table(('Criterion','Phase / recorded status','Evidence'),
            ((c.description,c.required_for+' / '+('planning receipt passed; execution remains open' if c.required_for=='both' and c.condition_id in passed
                else 'planning receipt passed' if c.condition_id in passed else c.status),_references(c.evidence)) for c in conditions))
    return html+_audit(action)


def render_instructions(request):
    request=RenderRequest.model_validate(request)
    recipe=request.handoff.recipe
    profile='validated_planning_draft' if recipe.origin=='validated_plan' else 'authored_manual_draft'
    diagnostics=[]
    if recipe.status!='ready_for_rendering': diagnostics.append('Canonical recipe is blocked')
    if request.manifest.status!='ready': diagnostics.append('Required CAD illustrations are missing')
    images={i.asset.record_id:i for i in request.images}
    if set(images)!={a.record_id for a in request.manifest.assets}:
        diagnostics.append('Manifest asset bytes are missing')
    for declaration in request.asset_declarations:
        if declaration.required and not any(a.step_id==declaration.step_id and a.record_id in images for a in request.manifest.assets):
            diagnostics.append(declaration.step_id+': required illustration absent')
    for action in recipe.actions:
        by_category={d.category:d for d in request.declarations if d.action==action.as_reference()}
        if any(c not in by_category or by_category[c].disposition=='missing' for c in content.CATEGORIES):
            diagnostics.append(action.record_id+': required sourced instruction content is missing')
    produced='diagnostic' if diagnostics else profile
    body=['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'">',
        '<title>'+escape(request.title)+'</title><style>',
        'body{font:16px/1.5 Arial,sans-serif;color:#17263c;max-width:1100px;margin:32px auto;padding:0 24px}',
        'h1,h2,h3{line-height:1.2}table{border-collapse:collapse;width:100%;table-layout:fixed}td,th{padding:8px;border:1px solid #b9c4cf;text-align:left;overflow-wrap:anywhere}',
        'pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 monospace;background:#f4f6f8;padding:12px}p,li{overflow-wrap:anywhere}img{width:100%;height:auto}.notice{padding:16px;background:#fff0cd}.step{margin-top:40px}.audit{margin:12px 0;color:#4c5f73}summary{cursor:pointer}',
        '@media print{body{max-width:none;margin:0;padding:0;font-size:10pt}.step{break-before:page}h2,h3{break-after:avoid}img{max-height:180mm;object-fit:contain}pre,table{font-size:8pt}tr{break-inside:avoid}.audit{display:none}}',
        '</style></head><body><h1>'+escape(request.title)+'</h1>',
        '<div class="notice"><strong>'+escape(produced)+'</strong> — draft. No production release. Future execution conditions remain open. Current scoped review and screen/print inspection status are recorded in the companion instruction JSON for this artifact.</div>',
        '<p>Assembly '+escape(recipe.context.assembly_id)+' · revision '+escape(recipe.context.assembly_revision)+'</p>',
        '<h2>Source and planning scope</h2>'+_table(('Source','Revision','SHA-256'),((s.source_id,s.revision,s.content_sha256) for s in recipe.context.sources))+_audit(recipe.context),
        '<p>Recipe origin: '+recipe.origin+'; physical scope: '+recipe.physical_scope+'.</p>']
    if recipe.findings:
        body.append('<h2>Declared scope and known gaps</h2><ul>'+''.join('<li>'+escape(f.severity+': '+f.message)+'</li>' for f in recipe.findings)+'</ul>')
    if diagnostics: body.append('<h2>Incomplete diagnostics</h2><ul>'+''.join('<li>'+escape(d)+'</li>' for d in diagnostics)+'</ul>')
    if request.conversion and request.conversion.initially_completed_actions:
        body.append('<h3>Previously completed planning context</h3>'+_pre(request.conversion.initially_completed_actions))
    body.append('<h3>Source BOM quantities and units</h3>'+_table(('Row / part / parent','Quantity / unit / basis / issue','Source row'),
        ((r.row_id+' / '+r.part_id+' / parent: '+str(r.parent_part_id),str(r.quantity.value)+' / '+str(r.quantity.unit)+' / '+r.quantity.basis+' / '+str(r.quantity.issue),r.source_id+' / '+r.source_row_id)
        for r in request.handoff.catalogue.model.inputs.bom_rows)))
    actions={a.record_id:a for a in recipe.actions}
    import base64
    for step in recipe.steps:
        body.append('<section class="step" id="'+escape(step.step_id,quote=True)+'"><h2>'+escape(step.step_id+' — '+step.title)+'</h2><p>'+escape(step.text)+'</p><p>Wording: '+step.wording_provenance+'; content review required.</p>')
        for use in step.actions:
            action=actions[use.action_id]
            body.append('<h3>'+escape(action.kind+' · '+action.record_id)+'</h3>')
            if use.segment>1: body.append('<p>Continuation segment '+str(use.segment)+'. Same physical occurrences; no additional part consumption.</p>')
            body.append(_action_summary(action,request.handoff.planning_condition_evidence))
            if request.conversion:
                prepared=next(c for c in request.conversion.request.content.actions if c.action.as_reference()==action.as_reference())
                body.append('<h3>Planning evidence, timing and readiness</h3><p>Original validation: '+escape(_references(prepared.original_evidence))+'</p>')
                if prepared.semantics.elapsed_seconds is not None:
                    body.append('<p>Required duration: '+str(prepared.semantics.elapsed_seconds)+' s. Clock requirement: '+escape(_references((prepared.semantics.clock_requirement,)))+'</p>')
                if prepared.semantics.effects:
                    effects=prepared.semantics.effects
                    body.append('<h3>State effects and recovery obligations</h3>'+_pre({
                        'occurrences':[o.model_dump(mode='json') for o in effects.occurrences],
                        'joints':[j.model_dump(mode='json') for j in effects.joints],
                        'invalidates_action_keys':effects.invalidates_action_keys,'invalidated_unit_ids':effects.invalidated_unit_ids,
                        'inventory':effects.inventory}))
                    for milestone in prepared.semantics.effects.milestones:
                        body.append('<p>Unit '+escape(milestone.unit_id)+': '+escape(milestone.stage)+'; previous stage '+escape(str(milestone.previous_stage))+'.</p>'+_table(
                            ('Readiness criterion','Phase / status','Source'),((c.description,c.required_for+' / '+c.status,_references(c.evidence)) for c in milestone.conditions)))
                if prepared.selected_devices:
                    body.append('<h3>Selected physical tools / fixtures</h3>'+_pre([d.model_dump(mode='json') for d in prepared.selected_devices]))
                if prepared.tool_selections:
                    body.append('<h3>Tool selection and source alternatives</h3>'+_pre([s.model_dump(mode='json') for s in prepared.tool_selections]))
                if prepared.requirements:
                    body.append('<h3>Applicable requirements and controls</h3>'+_table(('Requirement','Applicability / phase','Acceptance / source'),
                        ((r.requirement_id,r.applicability+' / '+r.required_for,r.acceptance_basis+'; '+_references(r.evidence_references)) for r in prepared.requirements)))
                body.append(_audit({'semantics':prepared.semantics.model_dump(mode='json'),
                    'before_after':prepared.step.model_dump(mode='json'),'original_receipts':[r.model_dump(mode='json') for r in prepared.original_evidence],
                    'tool_selections':[r.model_dump(mode='json') for r in prepared.tool_selections],
                    'selected_devices':[r.model_dump(mode='json') for r in prepared.selected_devices],
                    'requirements':[r.model_dump(mode='json') for r in prepared.requirements],
                    'planning_condition_receipts':[r.model_dump(mode='json') for r in request.handoff.planning_condition_evidence if r.action==action.as_reference()]}))
            for declaration in request.declarations:
                if declaration.action==action.as_reference():
                    body.append('<h3>'+declaration.category.capitalize()+' ('+declaration.disposition+')</h3><p>'+escape(declaration.text)+'</p><p>Author: '+escape(declaration.author)+'; source: '+escape(_references(declaration.evidence))+'</p>'+_audit(declaration))
            due=[r.model_dump(mode='json') for r in request.future_requirements if r.due_action_id==action.record_id]
            rules=[r.model_dump(mode='json') for r in request.future_constraints if (r.due_action or r.after)==action.as_reference()]
            if due or rules: body.append('<h3>Open future execution conditions</h3>'+_pre({'requirements':due,'prerequisites':rules}))
        for asset in request.manifest.assets:
            if asset.step_id==step.step_id and asset.record_id in images:
                encoded=base64.b64encode(images[asset.record_id].svg.encode()).decode('ascii')
                body.append('<img alt="'+escape(step.step_id+' static CAD target view; visual review pending',quote=True)+'" src="data:image/svg+xml;base64,'+encoded+'">')
        declaration=next(d for d in request.asset_declarations if d.step_id==step.step_id)
        if not any(a.step_id==step.step_id and a.record_id in images for a in request.manifest.assets):
            body.append('<p class="notice">'+('Required' if declaration.required else 'Optional')+' illustration omitted: '+escape(declaration.reason)+'. See source geometry diagnostics.</p>')
        body.append('</section>')
    if request.illustration_result:
        body.append('<h2>Illustration scope and omissions</h2>'+_pre({'limitations':request.illustration_result.limitations,'omissions':request.illustration_result.omissions}))
    body.append('<h2>Action-to-step trace</h2>'+_table(('Canonical action','Instruction steps'),((m.action.record_id,', '.join(m.step_ids)) for m in recipe.action_to_steps))+'</body></html>')
    html=''.join(body)
    artifact=ArtifactReference(artifact_id=request.record_id+':html',location=request.html_location,media_type='text/html',
        content_sha256=sha256(html.encode()).hexdigest(),byte_count=len(html.encode()))
    # Review records live in the JSON companion. Their addition does not mutate
    # HTML bytes or create a self-referential page/review revision cycle.
    basis=request.model_dump(mode='json')
    basis.pop('review_snapshot'); basis.pop('review_log'); basis.pop('inspections')
    render_key=sha256(canonical_json_bytes(basis)).hexdigest()
    page=InstructionPage(record_id=request.record_id+':page',revision=render_key,recipe=recipe.as_reference(),
        step_ids=tuple(s.step_id for s in recipe.steps),assets=tuple(i.asset.as_reference() for i in request.images),artifact=artifact)
    checks=tuple(DocumentIntegrityCheck(check=check,outcome='failed' if diagnostics else 'passed',
        owner_report=RecordReference(record_id=request.record_id+':render-basis',revision=request.revision,record_sha256=render_key),explanation='Exact source/recipe/page/asset identity and complete canonical content checks') for check in ('identity','units_and_content','asset_links'))
    checks+=tuple(DocumentIntegrityCheck(check=check,outcome='unassessed',explanation='Actual output inspection required') for check in ('screen_layout','print_layout','callout_legibility'))
    integrity=DocumentIntegrityReport(record_id=request.record_id+':integrity',revision=page.fingerprint(),context=recipe.context,
        recipe=recipe.as_reference(),illustration_manifest=request.manifest.as_reference(),pages=(page.as_reference(),),checks=checks)
    package=InstructionPackage(record_id=request.record_id+':package',revision=render_key,context=recipe.context,
        recipe=request.handoff,illustrations=request.manifest,pages=(page,),integrity=integrity,status='blocked' if diagnostics else 'draft')
    if request.inspections:
        package=_inspect_package(package,request.inspections,bool(request.images),bool(diagnostics))
    scopes=tuple((s,'pending') for s in ('engineering','content','visual'))
    if request.review_snapshot is not None:
        snapshot=request.review_snapshot
        expected_coverage=(request.conversion.request.content.request.coverage.as_reference(),) if request.conversion else ()
        expected_geometry=tuple(m.as_reference() for m in request.illustration_result.request.meshes) if request.illustration_result else ()
        if (snapshot.recipe!=recipe or snapshot.declarations!=request.declarations or snapshot.coverage!=expected_coverage
            or snapshot.geometry!=expected_geometry or snapshot.assets!=tuple(a.as_reference() for a in request.manifest.assets)
            or snapshot.pages!=(page.as_reference(),) or snapshot.integrity!=(package.integrity.as_reference(),)):
            raise ValueError('Rendered review snapshot is stale for content/assets/pages/integrity')
        scopes=tuple((s,review.review_status(request.review_log,snapshot,s)) for s in ('engineering','content','visual'))
    statuses={status for _,status in scopes}
    review_status=next(iter(statuses)) if len(statuses)==1 else 'mixed'
    data={'requested_profile':profile,'produced_profile':produced,'review':review_status,'review_scopes':dict(scopes),'release_authorized':False,
        'recipe':recipe.model_dump(mode='json'),'content':[d.model_dump(mode='json') for d in request.declarations],
        'prepared_actions':[c.model_dump(mode='json') for c in request.conversion.request.content.actions] if request.conversion else [],
        'future_requirements':[r.model_dump(mode='json') for r in request.future_requirements],
        'future_constraints':[r.model_dump(mode='json') for r in request.future_constraints],
        'package':package.model_dump(mode='json'),'diagnostics':diagnostics}
    return RenderResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,package=package,
        html=html,instruction_json=_json(data),diagnostics=tuple(diagnostics),requested_profile=profile,produced_profile=produced,
        review_status=review_status,review_scopes=scopes)


def inspect_render(result, inspections):
    """Attach actual screen/print inspection to exact bytes, never render success."""
    result=RenderResult.model_validate(result)
    if result!=render_instructions(result.request): raise ValueError('Altered rendered output')
    return _inspect_package(result.package,inspections,bool(result.request.images),bool(result.diagnostics))


def _inspect_package(package, inspections, has_images, diagnostics):
    inspections=tuple(VisualInspection.model_validate(i) for i in inspections)
    unique((i.mode for i in inspections),'inspection modes')
    page=package.pages[0]
    for report in inspections:
        if report.page!=page.as_reference() or report.artifact!=page.artifact or report.manifest!=package.illustrations.as_reference():
            raise ValueError('Inspection is stale for page/asset bytes')
        if has_images and report.callouts == 'not_applicable':
            raise ValueError('Rendered CAD callouts require actual legibility inspection')
    checks=list(package.integrity.checks[:3])
    for mode in ('screen','print'):
        report=next((i for i in inspections if i.mode==mode),None)
        checks.append(DocumentIntegrityCheck(check=mode+'_layout',outcome=report.layout if report else 'unassessed',
            owner_report=report.as_reference() if report else None,explanation=report.explanation if report else 'Actual output inspection required'))
    callout='unassessed'
    if len(inspections)==2:
        callout='failed' if any(i.callouts=='failed' for i in inspections) else 'passed'
    checks.append(DocumentIntegrityCheck(check='callout_legibility',outcome=callout,
        owner_report=inspections[0].as_reference() if inspections else None,explanation='Both screen and print callout inspection required'))
    integrity=package.integrity.validated_replace(revision=sha256(_json([i.model_dump(mode='json') for i in inspections]).encode()).hexdigest(),checks=tuple(checks))
    ready=not diagnostics and all(c.outcome in {'passed','not_applicable'} for c in checks)
    return package.validated_replace(revision=integrity.fingerprint(),integrity=integrity,
        status='delivery_ready_draft' if ready else 'blocked' if diagnostics or any(c.outcome=='failed' for c in checks) else 'draft')
