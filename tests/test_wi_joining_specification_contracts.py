import json
from pathlib import Path

import pytest
from work_instruction import assembly_joint_rules as rules, reviewed_joining_bridge as bridge


@pytest.mark.parametrize("module,stem", [(rules, "JOINING_SPECIFICATION_VALIDATOR"), (bridge, "JOINING_SPECIFICATION_HANDOFF")])
def test_exported_contracts_match_public_models(module, stem):
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/f"docs/{stem}_INDEX.json").read_text())
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text()) == getattr(module, item["class_name"]).model_json_schema()


def test_offline_examples_have_current_fingerprints_and_preserve_authority():
    root = Path(__file__).resolve().parents[1]
    validation = rules.ValidationRequest.model_validate_json((root/"examples/work_instruction/joining-specification-validator-request.v1.json").read_text())
    assert rules.validate_joining(validation).specifications[0].status == "complete"
    handoff_request = bridge.JoiningHandoffRequest.model_validate_json((root/"examples/work_instruction/joining-specification-handoff-request.v1.json").read_text())
    handoff = bridge.prepare_joining_handoff(handoff_request)
    assert handoff.joints[0].review_status == "not_supplied"
    assert handoff.validation.request.tooling.result.jobs[0].reviewed_selection is None
