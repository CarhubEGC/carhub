from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, create_autospec

import pytest
from flask import Flask
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import Conflict

from fakenodo import database
from fakenodo.app import create_app
from fakenodo.database import DepositionService
from fakenodo.routes import create_depositions_blueprint

DEPOSITIONS = "/api/deposit/depositions"
pytestmark = pytest.mark.unit


@pytest.fixture
def deposition_store():
    engine = MagicMock()
    connection = engine.begin.return_value.__enter__.return_value
    engine.connect.return_value.__enter__.return_value = connection
    return DepositionService(engine), connection


def test_store_creation_returns_inserted_identity(deposition_store):
    store, connection = deposition_store
    connection.execute.return_value.inserted_primary_key = (42,)

    assert store.create({"title": "Models"}) == {"id": 42, "conceptrecid": "42", "metadata": {"title": "Models"}}
    assert connection.execute.call_args.args[0].compile().params == {
        "metadata": {"title": "Models"},
        "published": False,
        "files": {},
    }


def deposition_row(**attributes):
    return SimpleNamespace(
        **{
            "id": 42,
            "concept_id": None,
            "metadata": {"title": "Old"},
            "published": False,
            "previous_id": None,
            "files": {},
            **attributes,
        }
    )


def test_get_and_list_serialize_rows(deposition_store):
    store, connection = deposition_store
    row = deposition_row(published=True, concept_id=17)
    connection.execute.return_value.one_or_none.return_value = row
    connection.execute.return_value.__iter__.return_value = iter([row])
    expected = {
        "id": 42,
        "conceptrecid": "17",
        "metadata": row.metadata,
        "doi": "10.5072/fakenodo.42",
        "conceptdoi": "10.5072/fakenodo.concept.17",
    }

    assert store.get(42) == expected
    assert store.list_all() == [expected]
    connection.execute.return_value.one_or_none.return_value = None
    assert store.get(99) is None


@pytest.mark.parametrize(
    "method,args,expected",
    [
        ("update_metadata", ({},), None),
        ("upload_file", ("model.uvl",), None),
        ("publish", (), None),
        ("new_version", (), None),
        ("delete", (), False),
    ],
)
def test_store_missing_deposition_never_writes(deposition_store, method, args, expected):
    store, connection = deposition_store
    connection.execute.return_value.one_or_none.return_value = None
    if method == "upload_file":
        args = (*args, FileStorage(stream=BytesIO(b"features")))

    assert getattr(store, method)(99, *args) is expected
    connection.execute.assert_called_once()
    assert connection.execute.call_args.args[0].is_select


def test_metadata_edit_preserves_published_doi(deposition_store):
    store, connection = deposition_store
    connection.execute.return_value.one_or_none.return_value = deposition_row(published=True)

    result = store.update_metadata(42, {"title": "Edited"})

    assert result["doi"] == "10.5072/fakenodo.42"
    assert result["metadata"] == {"title": "Edited"}
    assert connection.execute.call_args.args[0].is_update


@pytest.mark.parametrize("published", [False, True])
def test_upload_and_delete_only_modify_drafts(deposition_store, published):
    store, connection = deposition_store
    connection.execute.return_value.one_or_none.return_value = deposition_row(published=published)
    file = FileStorage(stream=BytesIO(b"abc"))

    if published:
        with pytest.raises(Conflict, match="change files"):
            store.upload_file(42, "model.uvl", file)
        with pytest.raises(Conflict, match="cannot be deleted"):
            store.delete(42)
        assert all(entry.args[0].is_select for entry in connection.execute.call_args_list)
    else:
        entry = store.upload_file(42, "model.uvl", file)
        assert entry == {
            "filename": "model.uvl",
            "filesize": 3,
            "checksum": "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        }
        assert connection.execute.call_args.args[0].compile().params["files"] == {"model.uvl": entry}
        assert store.delete(42) is True
        assert connection.execute.call_args.args[0].is_delete


@pytest.mark.parametrize("state", ["draft", "published", "unchanged-version", "changed-version"])
def test_publish_assigns_doi_only_when_version_can_be_published(deposition_store, state):
    store, connection = deposition_store
    version = state.endswith("version")
    row = deposition_row(published=state == "published", previous_id=17 if version else None, files={"model": "new"})
    previous = deposition_row(id=17, files={"model": "new" if state == "unchanged-version" else "old"})
    published = deposition_row(published=True)
    initial = Mock()
    initial.one_or_none.return_value = row
    if version:
        connection.execute.side_effect = [
            initial,
            Mock(**{"one.return_value": previous}),
            Mock(),
            Mock(**{"one.return_value": published}),
        ]
    else:
        connection.execute.side_effect = [initial, Mock(), Mock(**{"one.return_value": published})]

    if state == "unchanged-version":
        with pytest.raises(Conflict, match="Change or add files"):
            store.publish(42)
    else:
        assert store.publish(42)["doi"] == "10.5072/fakenodo.42"
    updates = [entry for entry in connection.execute.call_args_list if entry.args[0].is_update]
    assert len(updates) == int(state in ("draft", "changed-version"))


@pytest.mark.parametrize("state", ["original-draft", "new-draft", "existing-draft", "published-successor"])
def test_new_version_reuses_draft_or_requires_latest_publication(deposition_store, state):
    store, connection = deposition_store
    row = deposition_row(published=state != "original-draft", concept_id=17, files={"model": "original"})
    successor = None if state == "new-draft" else deposition_row(id=43, published=state == "published-successor")
    connection.execute.side_effect = [
        Mock(**{"one_or_none.return_value": row}),
        Mock(**{"one_or_none.return_value": successor}),
        Mock(inserted_primary_key=(43,)),
    ]

    if state in ("original-draft", "published-successor"):
        message = "Publish the deposition" if state == "original-draft" else "latest published deposition"
        with pytest.raises(Conflict, match=message):
            store.new_version(42)
    else:
        original, draft_id = store.new_version(42)
        assert (original["conceptrecid"], draft_id) == ("17", 43)
    inserts = [entry.args[0] for entry in connection.execute.call_args_list if entry.args[0].is_insert]
    if state == "new-draft":
        assert inserts[0].compile().params == {
            "metadata": row.metadata,
            "concept_id": 17,
            "previous_id": 42,
            "published": False,
            "files": row.files,
        }
    else:
        assert inserts == []


@pytest.mark.parametrize("remote", [False, True])
def test_store_configures_engine_without_connecting(monkeypatch, remote):
    create_engine = Mock()
    create_table = Mock()
    monkeypatch.setattr(database, "create_engine", create_engine)
    monkeypatch.setattr(database.deposits, "create", create_table)
    if remote:
        for key, value in {
            "HOST": "example.test",
            "PORT": "61000",
            "NAME": "fakenodo",
            "USER": "fakenodo",
            "PASSWORD": "contraseña",
        }.items():
            monkeypatch.setenv(f"FAKENODO_DB_{key}", value)
    else:
        monkeypatch.delenv("FAKENODO_DB_HOST", raising=False)

    assert DepositionService.from_environment().engine is create_engine.return_value
    url = create_engine.call_args.args[0]
    if remote:
        assert (url.drivername, url.host, url.port, url.database) == (
            "mariadb+pymysql",
            "example.test",
            61000,
            "fakenodo",
        )
        assert create_engine.call_args.kwargs["connect_args"]["password"] == "contraseña".encode("utf-8")
        create_table.assert_not_called()
    else:
        assert url == "sqlite://"
        create_table.assert_called_once_with(create_engine.return_value)


@pytest.mark.parametrize("legacy", [False, True])
def test_init_db_checks_schema_without_connecting(monkeypatch, legacy):
    import importlib

    app_module = importlib.import_module("fakenodo.app")
    store = Mock()
    monkeypatch.setattr(DepositionService, "from_environment", lambda: store)
    register = Mock()
    monkeypatch.setattr(database.deposits, "create", register)
    columns = ["id", "metadata"] if legacy else list(database.deposits.c.keys())
    inspector = Mock(**{"get_columns.return_value": [{"name": name} for name in columns]})
    monkeypatch.setattr(app_module, "inspect", Mock(return_value=inspector))

    result = create_app().test_cli_runner().invoke(args=["init-db"])

    register.assert_called_once_with(store.engine, checkfirst=True)
    assert result.exit_code == int(legacy)
    if legacy:
        assert "needs a migration" in result.output


@pytest.fixture
def fakenodo():
    store = create_autospec(DepositionService, instance=True, spec_set=True)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(create_depositions_blueprint(store))
    return app.test_client(), store


@pytest.mark.parametrize("suffix", ["", "/"])
def test_create_and_list_depositions(fakenodo, suffix):
    client, store = fakenodo
    metadata = {"title": "Dataset"}
    deposition = {"id": 1, "conceptrecid": "1", "metadata": metadata}
    store.create.return_value = deposition
    store.list_all.return_value = [deposition]

    response = client.post(DEPOSITIONS + suffix, json={"metadata": metadata})
    assert response.status_code == 201
    assert response.json == deposition
    store.create.assert_called_once_with(metadata)

    response = client.get(DEPOSITIONS + suffix)
    assert response.status_code == 200
    assert response.json == [deposition]
    store.list_all.assert_called_once_with()


@pytest.mark.parametrize(("method", "suffix"), [("POST", ""), ("PUT", "/1")])
@pytest.mark.parametrize("payload", [{}, {"metadata": []}, ["metadata"]])
def test_reject_invalid_metadata(fakenodo, method, suffix, payload):
    client, store = fakenodo
    response = client.open(DEPOSITIONS + suffix, method=method, json=payload)
    assert response.status_code == 400
    assert store.mock_calls == []


def test_delete_deposition(fakenodo):
    client, store = fakenodo
    store.delete.return_value = True
    response = client.delete(f"{DEPOSITIONS}/1")
    assert response.status_code == 204
    assert response.data == b""
    store.delete.assert_called_once_with(1)


def test_delete_published_deposition_returns_conflict(fakenodo):
    client, store = fakenodo
    store.delete.side_effect = Conflict("Published depositions cannot be deleted")

    response = client.delete(f"{DEPOSITIONS}/42")

    assert response.status_code == 409
    assert response.json == {"message": "Published depositions cannot be deleted"}
    store.delete.assert_called_once_with(42)


def test_upload_requires_multipart_file(fakenodo):
    client, store = fakenodo
    response = client.post(f"{DEPOSITIONS}/1/files", data={"name": "model.uvl"})
    assert response.status_code == 400
    store.upload_file.assert_not_called()


def test_upload_to_unknown_deposition_uses_file_name_from_multipart(fakenodo):
    client, store = fakenodo
    store.upload_file.return_value = None
    response = client.post(
        f"{DEPOSITIONS}/42/files",
        data={"file": (BytesIO(b"features"), "model.uvl")},
    )

    assert response.status_code == 404
    assert store.upload_file.call_args.args[:2] == (42, "model.uvl")


@pytest.mark.parametrize(
    ("method", "suffix", "operation", "kwargs"),
    [
        ("GET", "", "get", {}),
        ("PUT", "", "update_metadata", {"json": {"metadata": {}}}),
        ("POST", "/actions/publish", "publish", {}),
        ("POST", "/actions/newversion", "new_version", {}),
        ("DELETE", "", "delete", {}),
    ],
)
def test_unknown_deposition(fakenodo, method, suffix, operation, kwargs):
    client, store = fakenodo
    getattr(store, operation).return_value = False if operation == "delete" else None
    response = client.open(f"{DEPOSITIONS}/42{suffix}", method=method, **kwargs)
    assert response.status_code == 404
    assert response.json == {"message": "Deposition not found"}


def test_metadata_edit_returns_same_doi(fakenodo):
    client, store = fakenodo
    original = {"id": 1, "doi": "10.5072/zenodo.1", "conceptdoi": "10.5072/zenodo.100"}
    metadata = {"title": "Updated dataset"}
    store.get.return_value = original
    store.update_metadata.return_value = {**original, "metadata": metadata}

    before = client.get(f"{DEPOSITIONS}/1")
    updated = client.put(f"{DEPOSITIONS}/1", json={"metadata": metadata})

    assert before.status_code == updated.status_code == 200
    assert updated.json == {**before.json, "metadata": metadata}
    store.get.assert_called_once_with(1)
    store.update_metadata.assert_called_once_with(1, metadata)
    store.new_version.assert_not_called()


def test_publish_new_version_returns_new_doi_and_shared_concept_doi(fakenodo):
    client, store = fakenodo
    original = {"id": 1, "doi": "10.5072/zenodo.1", "conceptdoi": "10.5072/zenodo.100"}
    draft = {"id": 2, "conceptdoi": original["conceptdoi"]}
    published = {**draft, "doi": "10.5072/zenodo.2"}
    store.new_version.return_value = original, 2
    store.get.side_effect = [draft, published]
    store.publish.return_value = published

    def upload_file(deposition_id, name, file):
        assert deposition_id == 2
        assert name == "model.uvl"
        assert file.read() == b"features"
        return {"filename": name}

    store.upload_file.side_effect = upload_file

    new_version = client.post(f"{DEPOSITIONS}/1/actions/newversion")
    assert new_version.status_code == 201
    draft_url = new_version.json["links"]["latest_draft"]
    assert new_version.json == {**original, "links": {"latest_draft": f"http://localhost{DEPOSITIONS}/2"}}
    draft_response = client.get(draft_url)
    assert draft_response.status_code == 200
    assert draft_response.json == draft

    upload = client.post(
        f"{draft_url}/files",
        data={"name": "model.uvl", "file": (BytesIO(b"features"), "local.uvl")},
        content_type="multipart/form-data",
    )
    assert upload.status_code == 201
    assert upload.json == {"filename": "model.uvl"}

    publish = client.post(f"{draft_url}/actions/publish")
    assert publish.status_code == 202
    assert publish.json["doi"] != new_version.json["doi"]
    assert publish.json["conceptdoi"] == new_version.json["conceptdoi"]
    stored = client.get(draft_url)
    assert stored.status_code == 200
    assert stored.json == publish.json
    store.new_version.assert_called_once_with(1)
    store.publish.assert_called_once_with(2)
