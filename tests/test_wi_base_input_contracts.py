import json
from pathlib import Path

from work_instruction import joining_support_bridge as owner
from work_instruction import assembly_joint_rules as validator


def test_exported_base_input_contracts_and_offline_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/"docs/BASE_PLANNING_INPUT_HANDOFF_INDEX.json").read_text())
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text()) == getattr(owner, item["class_name"]).model_json_schema()
    serialized = (root/index["examples"][0]["path"]).read_text()
    document = json.loads(serialized)
    saved = document["joining"]["validation"]
    # Cold artifacts are explicitly verified by their semantic owner once.
    validator.reload_validation(json.dumps(saved),validator.ValidationRequest.model_validate(saved["request"]))
    request = owner.BaseInputRequest.model_validate_json(serialized)
    result = owner.prepare_base_inputs(request)
    assert result.status == "missing_or_conflicting_inputs"
    assert result.gravity_conversion.quantity.normalized.value == 9.81
    assert result.request.joining.validation.specifications[0].status == "complete"
