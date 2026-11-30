"""Program 31: local worksheet document and provenance-preserving draft import.

The static editor saves an authored draft. Only the graph owner assesses its
structure; neither layout nor a saved file establishes engineering validation.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Literal
from pydantic import model_validator
from .assembly_contracts import (AssemblyAction, AssemblyJoint, AuthoredOccurrence, InputSnapshot,
    FrameDefinition, InstructionStep, RecordReference)
from .cad_instruction_output import ContentDeclaration
from .contract_core import ContractModel, FiniteNumber, Identifier, Text, canonical_json_bytes
from .manual_assembly_service import WorksheetSnapshot, WorksheetEdit, ManualRequest, _edited, _json

SCHEMA = 'manual-assembly-worksheet/1'


class WorksheetBox(ContractModel):
    box_id: Identifier
    kind: Literal['part', 'subassembly', 'operation']
    label: Text
    x: FiniteNumber = 0.
    y: FiniteNumber = 0.
    occurrence_id: Identifier | None = None
    group_id: Identifier | None = None
    action: AssemblyAction | None = None
    note: str = ''


class WorksheetLink(ContractModel):
    link_id: Identifier
    kind: Literal['membership', 'prerequisite']
    source_box: Identifier
    target_box: Identifier
    evidence: tuple[RecordReference, ...] = ()


class WorksheetDocument(ContractModel):
    schema_version: Literal['manual-assembly-worksheet/1'] = SCHEMA
    boxes: tuple[WorksheetBox, ...] = ()
    links: tuple[WorksheetLink, ...] = ()
    frames: tuple[FrameDefinition, ...] = ()
    authored_occurrences: tuple[AuthoredOccurrence, ...] = ()
    joints: tuple[AssemblyJoint, ...] = ()
    steps: tuple[InstructionStep, ...] = ()
    declarations: tuple[ContentDeclaration, ...] = ()
    scope_occurrence_ids: tuple[Identifier, ...] = ()
    scope_description: Text | None = None
    notes: str = ''
    physical_validation: Literal['unassessed'] = 'unassessed'
    cad_viewer: Literal['unavailable'] = 'unavailable'


def document(snapshot):
    snapshot = WorksheetSnapshot.model_validate(snapshot)
    if snapshot.graph_schema != SCHEMA:
        raise ValueError('Unsupported worksheet graph schema')
    return WorksheetDocument.model_validate(_json(snapshot.graph_json))


def new_worksheet(inputs, *, assembly_id, assembly_revision, worksheet_id, revision, author,
                  authored_occurrences=(), frames=()):
    """Import supplied identities only; BOM quantities never invent occurrences."""
    inputs=InputSnapshot.model_validate(inputs)
    authored=tuple(AuthoredOccurrence.model_validate(o) for o in authored_occurrences)
    occurrences=(*inputs.occurrences,*authored)
    doc=WorksheetDocument(authored_occurrences=authored,frames=frames,
        boxes=tuple(WorksheetBox(box_id='part:'+o.occurrence_id,kind='part',label=o.definition_id,
            occurrence_id=o.occurrence_id,x=float((i%4)*240),y=float((i//4)*180)) for i,o in enumerate(occurrences)),
        scope_occurrence_ids=tuple(o.occurrence_id for o in occurrences))
    return WorksheetSnapshot(record_id=worksheet_id,revision=revision,assembly_id=assembly_id,assembly_revision=assembly_revision,
        inputs=inputs,authored_by=author,graph_schema=SCHEMA,graph_json=canonical_json_bytes(doc.model_dump(mode='json')).decode())


class EditorDraft(ContractModel):
    format: Literal['manual-worksheet-editor-draft/1'] = 'manual-worksheet-editor-draft/1'
    base_snapshot: WorksheetSnapshot
    document: WorksheetDocument
    author: Identifier
    new_revision: Text

    @model_validator(mode='after')
    def exact_base(self):
        document(self.base_snapshot)
        if self.new_revision == self.base_snapshot.revision:
            raise ValueError('Saved edits require a new worksheet revision')
        return self


def import_draft(value):
    """Create an unassessed snapshot; retain the exact base/edit provenance.

    Do not call this structural validation. Incomplete drafts remain editable.
    The existing service creates the atomic edit and revision lineage.
    """
    draft = EditorDraft.model_validate(value)
    # Include defaults in old documents before producing the exact edit batch.
    before = _json(draft.base_snapshot.graph_json)
    after = draft.document.model_dump(mode='json')
    edits = tuple(WorksheetEdit(operation='replace' if key in before else 'add', path=(key,),
        value_json=canonical_json_bytes(value).decode()) for key, value in after.items())
    request = ManualRequest(record_id=draft.base_snapshot.record_id+':editor:'+draft.new_revision,
        revision=draft.document.fingerprint(), operation='edit', snapshot=draft.base_snapshot,
        expected_snapshot=draft.base_snapshot.as_reference(), edits=edits,
        new_revision=draft.new_revision, authored_by=draft.author)
    return _edited(request)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--import-draft', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--schema', action='store_true')
    parser.add_argument('--new-from-inputs', type=Path)
    parser.add_argument('--assembly-id')
    parser.add_argument('--assembly-revision')
    parser.add_argument('--worksheet-id')
    parser.add_argument('--revision')
    parser.add_argument('--author')
    args = parser.parse_args(argv)
    if args.schema:
        print(json.dumps(EditorDraft.model_json_schema(), indent=2)); return 0
    if args.output is None or (args.import_draft is None)==(args.new_from_inputs is None):
        parser.error('Choose --import-draft or --new-from-inputs, and supply --output')
    if args.new_from_inputs:
        if not all((args.assembly_id,args.assembly_revision,args.worksheet_id,args.revision,args.author)):
            parser.error('New worksheets require assembly ID/revision, worksheet ID/revision and author')
        snapshot=new_worksheet(_json(args.new_from_inputs.read_text(encoding='utf-8')),assembly_id=args.assembly_id,
            assembly_revision=args.assembly_revision,worksheet_id=args.worksheet_id,revision=args.revision,author=args.author)
    else:
        snapshot = import_draft(_json(args.import_draft.read_text(encoding='utf-8')))
    # Exclusive creation avoids destroying a previous saved revision.
    with args.output.open('x', encoding='utf-8') as stream:
        stream.write(snapshot.model_dump_json(indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
