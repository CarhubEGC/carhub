from io import BytesIO

import pytest
from sqlalchemy import JSON, Column, Integer, MetaData, Table, create_engine, inspect

from fakenodo import database
from fakenodo.app import create_app
from fakenodo.database import DepositionService

DEPOSITIONS = "/api/deposit/depositions"
pytestmark = pytest.mark.integration


def test_deposition_lifecycle_uses_real_storage(monkeypatch):
    monkeypatch.delenv("FAKENODO_DB_HOST", raising=False)
    client = create_app().test_client()
    original = f"{DEPOSITIONS}/1"
    assert client.get(DEPOSITIONS).json == []
    assert client.post(DEPOSITIONS, json={"metadata": {"title": "Dataset"}}).status_code == 201
    assert client.post(f"{original}/actions/newversion").status_code == 409
    assert client.post(f"{original}/files", data={"file": (BytesIO(b"original"), "model.uvl")}).status_code == 201

    published = client.post(f"{original}/actions/publish")
    assert published.status_code == 202
    updated = client.put(original, json={"metadata": {"title": "Edited"}})
    assert updated.status_code == 200
    assert updated.json["doi"] == published.json["doi"]
    assert client.delete(original).status_code == 409
    assert client.post(f"{original}/files", data={"file": (BytesIO(b"changed"), "model.uvl")}).status_code == 409

    action = f"{original}/actions/newversion"
    version = client.post(action)
    assert version.status_code == 201
    draft = version.json["links"]["latest_draft"]
    assert client.post(action).json["links"]["latest_draft"] == draft
    assert client.get(draft).json["metadata"] == {"title": "Edited"}
    assert client.post(f"{draft}/files", data={"file": (BytesIO(b"original"), "model.uvl")}).status_code == 201
    assert client.post(f"{draft}/actions/publish").status_code == 409

    assert client.post(f"{draft}/files", data={"file": (BytesIO(b"changed"), "model.uvl")}).status_code == 201
    new_publication = client.post(f"{draft}/actions/publish")
    assert new_publication.status_code == 202
    assert new_publication.json["doi"] != published.json["doi"]
    assert new_publication.json["conceptdoi"] == published.json["conceptdoi"]
    assert client.post(f"{draft}/actions/publish").json == new_publication.json
    assert client.post(action).status_code == 409
    assert client.get(original).json == updated.json
    assert client.get(DEPOSITIONS).json == [updated.json, new_publication.json]

    disposable = client.post(f"{draft}/actions/newversion").json["links"]["latest_draft"]
    assert client.delete(disposable).status_code == 204
    assert client.get(disposable).status_code == 404


def test_app_uses_configured_database_to_create_and_read_deposition(monkeypatch):
    monkeypatch.setenv("FAKENODO_DB_HOST", "mariadb.example.test")
    monkeypatch.setenv("FAKENODO_DB_PORT", "61000")
    monkeypatch.setenv("FAKENODO_DB_NAME", "fakenodo")
    monkeypatch.setenv("FAKENODO_DB_USER", "fakenodo")
    monkeypatch.setenv("FAKENODO_DB_PASSWORD", "contraseña-de-prueba")
    engine = create_engine("sqlite://")
    database.deposits.create(engine)

    def use_test_engine(url, **kwargs):
        assert url.drivername == "mariadb+pymysql"
        assert (url.host, url.port, url.database) == ("mariadb.example.test", 61000, "fakenodo")
        assert url.username == "fakenodo"
        assert kwargs["connect_args"]["password"] == "contraseña-de-prueba".encode("utf-8")
        return engine

    monkeypatch.setattr(database, "create_engine", use_test_engine)
    try:
        created = create_app().test_client().post(DEPOSITIONS, json={"metadata": {"title": "Dataset"}})
        assert created.status_code == 201
        assert created.json == {"id": 1, "conceptrecid": "1", "metadata": {"title": "Dataset"}}

        client = create_app().test_client()
        read = client.get(f"{DEPOSITIONS}/1")
        assert read.status_code == 200
        assert read.json == created.json
        assert client.get(f"{DEPOSITIONS}/2").status_code == 404
    finally:
        engine.dispose()


@pytest.mark.parametrize("legacy_schema", [False, True])
def test_init_db_handles_empty_and_legacy_databases(monkeypatch, tmp_path, legacy_schema):
    engine = create_engine(f"sqlite:///{(tmp_path / 'fakenodo.db').as_posix()}")
    if legacy_schema:
        Table(
            "deposits",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("metadata", JSON, nullable=False),
        ).create(engine)
    monkeypatch.setattr(DepositionService, "from_environment", lambda: DepositionService(engine))
    runner = create_app().test_cli_runner()

    try:
        result = runner.invoke(args=["init-db"])
        columns = {column["name"] for column in inspect(engine).get_columns("deposits")}
        if legacy_schema:
            assert result.exit_code == 1
            assert "needs a migration" in result.output
            assert columns == {"id", "metadata"}
        else:
            assert result.exit_code == 0, result.output
            assert columns == set(database.deposits.c.keys())
            assert runner.invoke(args=["init-db"]).exit_code == 0
    finally:
        engine.dispose()


def test_recreating_a_deleted_version_draft_preserves_the_original(monkeypatch):
    monkeypatch.delenv("FAKENODO_DB_HOST", raising=False)
    client = create_app().test_client()
    created = client.post(DEPOSITIONS, json={"metadata": {}})
    assert created.status_code == 201
    original = f"{DEPOSITIONS}/{created.json['id']}"
    published = client.post(f"{original}/actions/publish")
    assert published.status_code == 202
    action = f"{original}/actions/newversion"

    first_version = client.post(action)
    assert first_version.status_code == 201
    first_draft = first_version.json["links"]["latest_draft"]
    assert client.delete(first_draft).status_code == 204
    assert client.delete(first_draft).status_code == 404

    second_version = client.post(action)
    assert second_version.status_code == 201
    second_draft = second_version.json["links"]["latest_draft"]
    assert second_draft != first_draft
    assert client.get(first_draft).status_code == 404
    assert client.get(second_draft).json["conceptrecid"] == published.json["conceptrecid"]
    assert client.get(original).json == published.json
