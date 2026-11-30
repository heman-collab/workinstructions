import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def offline_description_stage(monkeypatch):
    """Tests stay offline: the description stage would otherwise call the model
    named in ollama_config.json. Tests about model configuration override this."""
    monkeypatch.setenv('STONAIR_DESCRIPTION_MODEL','none')
