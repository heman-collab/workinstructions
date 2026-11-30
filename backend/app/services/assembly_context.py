"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


import re

from copy import deepcopy

VERSION = 'assembly-context-1'

def _label(value):
    return ' '.join(re.findall(r'\w+', str(value or '').casefold()))

def understand_assembly(result):
    """Build a serializable evidence projection from any reconstruction result."""
    components = {c['component_id']: c for c in result['components']}
    nodes = {h['component_id']: {'id': h['component_id'], 'parent_id': h.get('parent_id') or '',
             'description': components.get(h['component_id'], {}).get('description', ''),
             'virtual': h['component_id'] not in components} for h in result.get('hierarchy', [])}
    for ident, c in components.items():
        nodes.setdefault(ident, {'id': ident, 'parent_id': c.get('parent_id') or '',
                                'description': c.get('description', ''), 'virtual': False})
    sources = {r['component_id']: r for r in result.get('source_rows', [])}
    for row in sources.values():
        parent = row.get('parent_id')
        if parent in nodes and nodes[parent]['virtual']:
            nodes[parent]['description'] = row.get('fields', {}).get('parent_description') or nodes[parent]['description']
    records = []
    for ident, c in components.items():
        evidence = [sources[s].get('evidence_reference') for s in c.get('source_ids', []) if s in sources]
        chain, seen, current, gaps = [], set(), ident, []
        while current:
            if current in seen:
                gaps.append('parent_cycle'); break
            seen.add(current)
            if current not in nodes:
                chain.append({'id': current, 'description': '', 'virtual': True})
                gaps.append('parent_missing_from_bom'); break
            node = nodes[current]
            chain.append({'id': current, 'description': node['description'], 'virtual': node['virtual']})
            current = node['parent_id']
        proposals = []
        if not c.get('parent_id'):
            labels = {_label(sources[s].get('fields', {}).get('parent_description'))
                      for s in c.get('source_ids', []) if s in sources}
            labels.discard('')
            # Explicit relational wording supplies a proposal, never a fabricated edge.
            for phrase in re.split(r'\b(?:for|in|inside|of)\b', str(c.get('description', '')), flags=re.I)[1:]:
                labels.add(_label(phrase))
            proposals = [n['id'] for n in nodes.values() if n['id'] != ident and _label(n['description']) in labels]
            if len(proposals) > 1:
                gaps.append('ambiguous_parent_description')
            elif proposals:
                gaps.append('parent_description_match_requires_review')
            else:
                gaps.append('direct_parent_not_stated')
        records.append({'component_id': ident, 'source_ids': list(c.get('source_ids', [])),
                        'path': chain, 'parent_candidates': proposals,
                        'relationship_basis': 'explicit_parent_id' if c.get('parent_id') else 'bom_membership_only',
                        'final_destination': result.get('product_name', ''),
                        'destination_basis': 'user_supplied_bom_product_context_not_verified_attachment',
                        'gaps': gaps, 'evidence': evidence, 'confidence': None})
    return {'version': VERSION, 'product_name': result.get('product_name', ''), 'components': records,
            'training_records': [{'component_id': r['component_id'],
                'features': {'description': components[r['component_id']].get('description'),
                             'source_ids': r['source_ids'], 'product_name': result.get('product_name'),
                             'stated_parent_id': components[r['component_id']].get('parent_id')},
                'proposed_path': r['path'], 'evidence': r['evidence'],
                'review_status': 'unreviewed', 'verified_parent_id': None,
                'verified_product_membership': None} for r in records]}

def apply_assembly_context(result):
    """Annotate in-flight output and quarantine ungrounded integration suggestions.

Manufacturing alternatives and original BOM rows are never removed. An integration
chain must have every assembly label grounded in the ancestry or named destination;
otherwise the whole chain is held, avoiding a falsely joined partial sequence.
"""
    context = understand_assembly(result)
    records = {r['component_id']: r for r in context['components']}
    suppressed = []
    for c in result['components']:
        record = records[c['component_id']]
        c['assembly_context'] = record
        labels = [_label(n['description']) for n in record['path'][1:] if _label(n['description'])]
        destination = _label(result.get('product_name'))
        if destination and (not labels or labels[-1] != destination):
            labels.append(destination)
        for candidate in c.get('reference_candidates', []):
            path = candidate.get('integration_template_path', [])
            unsupported = [key for key in path if _label(result.get('integration_templates', {}).get(key, {}).get('name')) not in labels]
            position, ordered = 0, True
            for key in path:
                label = _label(result.get('integration_templates', {}).get(key, {}).get('name'))
                try:
                    position = labels.index(label, position) + 1
                except ValueError:
                    ordered = False; break
            if path and (unsupported or not ordered or 'parent_cycle' in record['gaps'] or 'parent_missing_from_bom' in record['gaps']):
                suppressed.append({'component_id': c['component_id'], 'reference_id': candidate['reference_id'],
                    'integration_template_path': deepcopy(path), 'unsupported_template_ids': unsupported,
                    'reason': 'assembly_chain_not_grounded_in_bom_ancestry', 'order_supported': ordered, 'evidence': record['evidence']})
                candidate['integration_template_path'] = []
                candidate.setdefault('warnings', []).append('Assembly context held reference integration chain for review; see suppressed suggestions.')
    context['suppressed_suggestions'] = suppressed
    context['limitations'] = ['Exact label grounding is conservative; synonyms require review.',
        'BOM membership does not verify physical fit, attachment, completeness or quantities.',
        'No weights trained; unreviewed records are not supervised labels.']
    result['assembly_context'] = context
    result.setdefault('summary', {})['assembly_suggestions_held_for_review'] = len(suppressed)
    return result
