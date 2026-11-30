"""Readable review-only output from the native CAD proposal, without release authority."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from itertools import product
from pathlib import Path

from .cad_sequence_proposal import ProposalResult


UNRESOLVED = (
    'Joining method, fastener specification and tightening torque are not established.',
    'Tools, fixtures, lifting method and stable support require engineering review.',
    'Workplace hazards, protective equipment and safety controls are not established.',
    'Acceptance criteria, inspection method and production approval are not supplied.',
)


def envelope_diagram(proposal, part_name):
    boxes = [b for b in proposal.request.envelopes if b.bounds]
    if not boxes:
        return ''
    def project(p):return p[0]-.6*p[1],-.3*p[0]-.3*p[1]-p[2]
    corners = [[project(p) for p in product(*zip(b.bounds.minimum,b.bounds.maximum))] for b in boxes]
    lo = [min(p[i] for c in corners for p in c) for i in range(2)]
    hi = [max(p[i] for c in corners for p in c) for i in range(2)]
    scale = min(600/max(hi[0]-lo[0],1),220/max(hi[1]-lo[1],1))
    marks = []
    for number, points in enumerate(corners, 1):
        points=[(40+(p[0]-lo[0])*scale,35+(p[1]-lo[1])*scale) for p in points]
        lines=' '.join(f'M {points[i][0]:.2f} {points[i][1]:.2f} L {points[j][0]:.2f} {points[j][1]:.2f}' for i in range(8) for j in range(i+1,8) if (i^j) in (1,2,4))
        x,y=(sum(p[i] for p in points)/8 for i in range(2))
        marks.append(f'<path d="{lines}" fill="none" stroke="#126d68"/><circle cx="{x:.2f}" cy="{y:.2f}" r="10" fill="white"/><text x="{x:.2f}" y="{y+5:.2f}" text-anchor="middle" fill="#153340" font-size="15">{number}</text>')
    legend=''.join(f'<li>{number}. {html.escape(part_name(b.occurrence_id))}</li>' for number,b in enumerate(boxes,1))
    return '<section><h2>CAD layout reference</h2><p>Projected measured bounding boxes, not part shapes or an assembly path. Numbers identify the parts below; they are not sequence numbers.</p><svg role="img" aria-label="CAD bounding-box layout" viewBox="0 0 680 300" style="width:100%;height:auto">'+''.join(marks)+'</svg><ul style="list-style:none;padding-left:0">'+legend+'</ul></section>'


def render_review(proposal: ProposalResult, *, title: str, source_sha256: str, declarations=None):
    """Render only the retained native order; never invent unresolved assembly steps."""
    units = {u.unit_id: u for u in proposal.request.units}
    inputs = proposal.request.model.inputs
    occurrences = {o.occurrence_id: o for o in inputs.occurrences}
    rows = {r.row_id: r for r in inputs.bom_rows}
    mapped = {m.occurrence_id: rows[m.bom_row_ids[0]] for m in inputs.mappings
        if m.status == 'matched' and len(m.bom_row_ids) == 1}
    labels = {}
    unresolved = list(UNRESOLVED)
    declaration_section = ''
    if declarations is not None:
        from .review_declarations import ReviewDeclarations
        declarations = ReviewDeclarations.model_validate(declarations)
        unresolved[0] = 'Fillet welding and nominal size are user-declared. Joint locations, weld length/side, size basis, procedure and inspection requirements remain unresolved.'
        weld = f'Fillet weld — {declarations.nominal_size_inch:g} inch ({declarations.nominal_size_mm:g} mm) nominal size'
        declaration_section = '<section><h2>User-supplied joining instruction</h2><p>'+html.escape(weld)+'</p><p>Source: '+html.escape(declarations.source)+'</p><p>This assembly-level declaration does not identify weld locations, weld lengths, sides or a qualified procedure. It has not been assigned automatically to individual joints.</p></section>'
    if any(m.status != 'matched' for m in inputs.mappings):
        unresolved.append('CAD/BOM associations are not all validated. CAD labels identify unmatched parts in this draft.')
    for record in proposal.request.interface_records:
        payload = json.loads(record.data_json)
        mating = payload.get('request', {}).get('mating', {}).get('request', {}).get('settings', {})
        if mating.get('max_instance_pairs') == 0 or mating.get('max_face_pairs') == 0:
            note = 'Saved mating-analysis limits skip part-pair or face-pair checks. Connection completeness has not been established.'
            if note not in unresolved:unresolved.append(note)
        catalog = payload.get('request', {}).get('scene', {}).get('request', {}).get('catalog', {}).get('catalog', {})
        for item in catalog.get('definitions', []):
            if item.get('original_name'):
                labels[item['definition']['definition_id']] = item['original_name']
    def part_name(identity):
        row = mapped.get(identity)
        definition = occurrences[identity].definition_id
        if row:
            name = row.part_id or labels.get(definition, definition)
            return name+' — '+row.description if row.description and row.description != name else name
        return labels.get(definition, definition)
    missing_solids=[part_name(o.occurrence_id) for o in inputs.occurrences if o.geometry_reference is None]
    if missing_solids:
        unresolved.append('Live solid geometry is not verified for '+', '.join(missing_solids)+'. This proposal uses retained measured envelopes only; solid collision checks remain unresolved.')
    steps = []
    for index, identity in enumerate(proposal.proposed_order, 1):
        unit = units[identity]
        steps.append({'number': index, 'unit_id': identity,
            'parts': list(unit.occurrence_ids),
            'part_names': [part_name(o) for o in unit.occurrence_ids],
            'cad_positions': [{'part':part_name(o),'frame':occurrences[o].placement.parent_frame_id,
                'unit':occurrences[o].placement.translation_unit,
                'xyz':[occurrences[o].placement.matrix[i] for i in (3,7,11)]}
                for o in unit.occurrence_ids if occurrences[o].placement],
            'instruction': 'Candidate operation: position these parts to match their placement and orientation in the source CAD assembly.',
            'status': 'candidate — engineering review required',
            'unresolved': list(UNRESOLVED)})
    if declarations is not None:
        for step in steps:
            step.update(tooling='', support='', safety='')
            step['unresolved'][0] = unresolved[0]
    result = {'profile': 'engineering_review_draft', 'release_authorized': False,
        'production_pipeline_complete': False, 'validated_instruction_renderer_used': False,
        'physical_validation': 'not_assessed', 'title': title,
        'proposal_source_sha256': source_sha256, 'proposal_reference': proposal.as_reference().model_dump(mode='json'),
        'termination': proposal.termination, 'termination_reason': proposal.termination_reason,
        'steps': steps, 'unresolved_core': list(proposal.unresolved_core),
        'fixed_base_units': list(proposal.request.fixed_base_units),
        'unresolved_facts': unresolved, 'limitations': list(proposal.limitations)}
    if declarations is not None:
        result['user_declarations'] = declarations.model_dump(mode='json')
        result['user_declaration_reference'] = declarations.as_reference().model_dump(mode='json')
        result['blank_fields_status'] = 'deferred_by_user_not_validated'
    e = html.escape
    def coordinates(step):
        return ''.join('<p>CAD reference origin for '+e(p['part'])+': '+', '.join(axis+' '+format(value,'.3f') for axis,value in zip('XYZ',p['xyz']))+' '+e(p['unit'])+' in frame '+e(p['frame'])+'.</p>' for p in step['cad_positions'])
    sections = ''.join(f'<section><h2>Candidate step {s["number"]} · {e(", ".join(s["part_names"]))}</h2><p class="source">CAD identity: {e(", ".join(s["parts"]))}</p>'
        f'<p>{e(s["instruction"])}</p><p>Confirm sequence, access and support before writing the production operation. '
        + ('Joint-specific welding details remain unresolved.</p><table><tr><th>Tooling</th><td></td></tr><tr><th>Support</th><td></td></tr><tr><th>Safety</th><td></td></tr></table>' if declarations is not None else 'Joining, torque, tooling and safety details remain unresolved.</p>')+coordinates(s)+'</section>' for s in steps)
    if not steps:
        sections = '<section><h2>Assembly sequence unresolved</h2><p>The native planner did not establish a candidate order. No assembly steps have been invented.</p></section>'
    core = ('<section><h2>Parts without a resolved sequence</h2><ul>'+''.join('<li>'+e(i)+'</li>' for i in proposal.unresolved_core)+'</ul></section>') if proposal.unresolved_core else ''
    bases = ('<section><h2>Supplied fixed-base hypothesis</h2><p>'+e(', '.join(part_name(o) for u in proposal.request.fixed_base_units for o in units[u].occurrence_ids))+'</p><p>These parts were held fixed by the diagnostic request. Their support and stability are not validated.</p></section>') if proposal.request.fixed_base_units else ''
    parts_table = '<section><h2>CAD part checklist</h2><p>Each row identifies one physical occurrence in the imported assembly.</p><table><thead><tr><th>Part</th><th>CAD identity</th></tr></thead><tbody>'+''.join('<tr><td>'+e(part_name(i))+'</td><td>'+e(i)+'</td></tr>' for i in sorted(occurrences))+'</tbody></table></section>'
    diagram = envelope_diagram(proposal, part_name)
    document = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)} — review draft</title>
<style>body{{font:17px/1.6 system-ui,sans-serif;color:#183340;background:#edf3f5;margin:0}}main{{max-width:920px;margin:32px auto;padding:32px;background:white}}h1{{line-height:1.2}}h2{{font-size:22px;overflow-wrap:anywhere}}.banner{{background:#fff2cd;border-left:5px solid #a86600;padding:18px}}section{{padding:16px 0;border-bottom:1px solid #cad6dc;break-inside:avoid}}table{{width:100%;border-collapse:collapse;font-size:14px;table-layout:fixed}}td,th{{text-align:left;border-bottom:1px solid #cad6dc;padding:8px;overflow-wrap:anywhere}}.parts{{font-weight:600;overflow-wrap:anywhere}}.source{{font-size:12px;overflow-wrap:anywhere}}@media print{{body{{background:white}}main{{margin:0;padding:0}}.banner{{border:2px solid #a86600}}}}</style></head><body><main>
<p>STONAIR · Work instructions</p><h1>{e(title)}</h1><div class="banner"><strong>ENGINEERING-REVIEW DRAFT · NOT RELEASED FOR PRODUCTION</strong><p>CAD-derived candidate sequence. Physical feasibility, joining and workplace safety have not been validated. Review this document before preparing executable instructions.</p></div>
<section><h2>Scope and result</h2><p>{len(proposal.request.model.occurrence_ids())} CAD part occurrences; {len(steps)} candidate steps. Sequence proposal result: {e(proposal.termination.replace('_',' '))}.</p><p>{e(proposal.termination_reason)}</p><p>The production-validation pipeline is not complete. The order below is the native planner’s reversed removal hypothesis. CAD positions describe the target assembly; they do not establish a safe installation path.</p></section>
{declaration_section}{diagram}{bases}{sections}{core}{parts_table}<section><h2>Information still needed for production</h2><ul>{''.join('<li>'+e(v)+'</li>' for v in unresolved)}</ul><p>No reference process sheet was supplied. This generated draft does not imply that one exists or has been approved.</p></section>
<section><h2>Analysis limitations</h2><ul>{''.join('<li>'+e(v)+'</li>' for v in proposal.limitations)}</ul></section>
<p class="source">Native proposal: {e(proposal.record_id)} · revision {e(proposal.revision)}<br>Source SHA-256: {e(source_sha256)}</p></main></body></html>'''
    return result, document


def publish_review(proposal_path: Path, output: Path, title='Assembly work instruction review', *, declarations=None):
    raw = proposal_path.read_bytes()
    proposal = ProposalResult.model_validate_json(raw)
    data, document = render_review(proposal, title=title, source_sha256=hashlib.sha256(raw).hexdigest(), declarations=declarations)
    output.mkdir(parents=True, exist_ok=True)
    manifest = output/'instructions.json'
    if manifest.exists() and json.loads(manifest.read_text(encoding='utf-8')).get('profile') != 'engineering_review_draft':
        raise ValueError('Refusing to replace a different instruction artifact')
    # Publish the discovery manifest last so the UI cannot discover missing HTML.
    for name, value in [('instructions.html', document), ('instructions.json', json.dumps(data, indent=2))]:
        target = output / name
        temporary = target.with_suffix(target.suffix+'.tmp')
        temporary.write_text(value, encoding='utf-8')
        os.replace(temporary, target)
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proposal', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--title', default='Assembly work instruction review')
    args = parser.parse_args()
    result = publish_review(args.proposal, args.output, args.title)
    print(json.dumps({'profile': result['profile'], 'steps': len(result['steps']), 'unresolved_core': result['unresolved_core']}))
