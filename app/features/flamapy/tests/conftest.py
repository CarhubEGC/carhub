import pytest


@pytest.fixture(autouse=True)
def isolate_uploads(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
