"""Completeness guard: integration tracking must match the frozen graph exactly."""
from copy import deepcopy
import pytest
from tools import build_work_instruction_integration_ledger as inventory


def test_full_graph_contains_every_frozen_node_and_connection_without_ui_inflation():
    ledger=inventory.build()
    assert inventory.validate(ledger)=={'nodes':86,'connections':537,'verified_nodes':0,'verified_connections':0}
    assert len(ledger['ui_integrations_outside_mindmap_count'])==4
    assert not {u['id'] for u in ledger['ui_integrations_outside_mindmap_count']} & {n['id'] for n in ledger['nodes']}


@pytest.mark.parametrize('defect',['missing_node','duplicate_node','missing_edge','changed_contract','unproved_pass'])
def test_incomplete_or_unproved_coverage_is_rejected(defect):
    ledger=inventory.build()
    if defect=='missing_node':ledger['nodes'].pop()
    if defect=='duplicate_node':ledger['nodes'][-1]=deepcopy(ledger['nodes'][0])
    if defect=='missing_edge':ledger['connections'].pop()
    if defect=='changed_contract':ledger['connections'][0]['architecture']['input']='Invented handoff'
    if defect=='unproved_pass':ledger['connections'][0]['audit']['status']='verified'
    with pytest.raises(AssertionError):inventory.validate(ledger)


def test_regeneration_preserves_scoped_audit_evidence_without_promoting_other_edges():
    original=inventory.build()
    original['factory_acceptance']={'status':'blocked_missing_engineering_inputs','result_file':'docs/acceptance.json'}
    audit=original['connections'][0]['audit']
    audit.update(status='blocked_missing_input',code_evidence=['example.py:12'],tests=['test_example'],blocker='Explicit test sentinel')
    rebuilt=inventory.build(previous=original)
    assert rebuilt['factory_acceptance']==original['factory_acceptance']
    assert rebuilt['connections'][0]['audit']==audit
    assert all(e['audit']['status']=='unreviewed' for e in rebuilt['connections'][1:])
    inventory.validate(rebuilt)
