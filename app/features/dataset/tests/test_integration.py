"""HTTP integration tests for dataset via the Flask test client.

Covers the HTML routes (list / DOI landing page / unsynchronized view / temp
file endpoints) as well as the ``/api/v1/datasets`` REST resource.
"""

import io
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from urllib.parse import urlsplit
from zipfile import ZipFile

import pytest
from bs4 import BeautifulSoup
from flask import Flask

from app.features.auth.repositories import UserRepository
from app.features.dataset.models import Author, BaseDataSet, DataSetRevision, PublicationType
from app.features.dataset.repositories import DataSetRepository, DOIMappingRepository, DSMetaDataRepository
from app.features.featuremodel.repositories import FeatureModelRepository, FMMetaDataRepository
from app.features.hubfile.repositories import HubfileRepository
from app.features.uvl.models import UvlDataSet
from fakenodo.database import DepositionService, deposits
from fakenodo.routes import create_depositions_blueprint

pytestmark = pytest.mark.integration


def _signup(test_client, email="owner@example.com", password="ownerpass"):
    """Register a user through the auth blueprint; the response leaves them logged in."""
    response = test_client.post(
        "/signup/",
        data={"email": email, "password": password, "name": "Olivia", "surname": "Owner"},
        follow_redirects=False,
    )
    assert response.status_code in (302, 303)
    with test_client.application.app_context():
        return UserRepository().get_by_email(email).id


def _make_dataset(user_id, title="Sample dataset", doi=None, tags="tag1,tag2"):
    meta = DSMetaDataRepository().create(
        title=title,
        description=f"Description for {title}",
        publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
        dataset_doi=doi,
        deposition_id=7,
        tags=tags,
    )
    return DataSetRepository().create(
        user_id=user_id,
        ds_meta_data_id=meta.id,
        created_at=datetime.now(timezone.utc),
    )


def _attach_file(dataset, name="file1.uvl", size=2048):
    fm_meta = FMMetaDataRepository().create(
        data_set_filename=name,
        title="Feature model",
        description="A feature model",
        publication_type=PublicationType.SOFTWARE_DOCUMENTATION,
    )
    feature_model = FeatureModelRepository().create(data_set_id=dataset.id, fm_meta_data_id=fm_meta.id)
    return HubfileRepository().create(name=name, checksum="deadbeef", size=size, feature_model_id=feature_model.id)


def _history_values(entry):
    return [" ".join(value.get_text(" ").split()) for value in entry.select("dd")]


def test_upload_page_redirects_anonymous_visitors_to_login(test_client):
    response = test_client.get("/dataset/upload", follow_redirects=False)

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_list_dataset_shows_only_the_logged_in_users_datasets(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        stranger = UserRepository().create(email="stranger@example.com", password="pass")
        _make_dataset(user_id, title="My published dataset", doi="10.1234/mine")
        _make_dataset(user_id, title="My local dataset")
        _make_dataset(stranger.id, title="Somebody elses dataset", doi="10.1234/theirs")

    response = test_client.get("/dataset/list")
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "My published dataset" in body
    assert "My local dataset" in body
    assert "Somebody elses dataset" not in body


def test_unsynchronized_dataset_page_renders_for_its_owner(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        dataset_id = _make_dataset(user_id, title="Work in progress").id

    response = test_client.get(f"/dataset/unsynchronized/{dataset_id}/")
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Work in progress" in body
    assert "Data Management Plan" in body


def test_editing_dataset_metadata_records_and_displays_history(test_client, monkeypatch):
    monkeypatch.setattr("app.features.uvl.routes.service.update_deposition_metadata", lambda *_: None)
    user_id = _signup(test_client)
    doi = "10.1234/versioned"
    dataset_url = f"/doi/{doi}/"
    with test_client.application.app_context():
        dataset_id = _make_dataset(user_id, title="Versioned dataset", doi=doi).id

    assert f"/uvl/{dataset_id}/edit".encode() in test_client.get(dataset_url).data
    assert test_client.get(f"/cars/{dataset_id}/edit").status_code == 404
    for path, version, title in [("uvl", "v1.1", "Updated dataset"), ("dataset", "v1.2", "Updated again")]:
        response = test_client.post(
            f"/{path}/{dataset_id}/edit",
            data={
                "title": title,
                "desc": f"Description for {title}",
                "tags": "tag1,tag2",
                "authors-0-name": "Dataset author",
            },
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert response.request.path == dataset_url
        assert b'id="dataset_version">' + version.encode() + b"</span>" in response.data

    response = test_client.post(
        f"/dataset/{dataset_id}/edit",
        data={
            "title": "Updated again",
            "desc": "Description for Updated again",
            "tags": "tag1,tag2",
            "authors-0-name": "Dataset author",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    history = BeautifulSoup(response.data, "html.parser").select_one("#dataset_revision_history")
    assert history is not None
    entries = history.find_all("li", recursive=False)
    assert [entry.strong.get_text(strip=True) for entry in entries] == ["v1.2", "v1.1"]
    for entry, before, after in zip(
        entries, ["Updated dataset", "Versioned dataset"], ["Updated again", "Updated dataset"]
    ):
        assert "Olivia Owner" in entry.get_text(" ", strip=True)
        assert [field.get_text(strip=True) for field in entry.select("dt")][:2] == ["Title", "Description"]
        assert _history_values(entry)[:4] == [
            f"Before {before}",
            f"After {after}",
            f"Before Description for {before}",
            f"After Description for {after}",
        ]
    assert _history_values(entries[1])[4:] == ["Before —", "After Dataset author"]

    with test_client.application.app_context():
        revisions = DataSetRevision.query.filter_by(dataset_id=dataset_id).order_by(DataSetRevision.id).all()
        assert [revision.version for revision in revisions] == ["v1.1", "v1.2"]
        first, second = revisions
        assert first.editor_id == second.editor_id == user_id
        assert first.created_at <= second.created_at
        for entry, revision in zip(entries, reversed(revisions)):
            assert entry.time["datetime"] == f"{revision.created_at.isoformat()}Z"
        assert first.changes["authors"]["after"][0]["name"] == "Dataset author"
        assert second.changes == {
            "title": {"before": "Updated dataset", "after": "Updated again"},
            "description": {
                "before": "Description for Updated dataset",
                "after": "Description for Updated again",
            },
        }


def test_published_dataset_edit_keeps_fakenodo_doi_version_history_and_files(test_client, monkeypatch):
    monkeypatch.delenv("FAKENODO_DB_HOST", raising=False)
    monkeypatch.setenv("ZENODO_API_URL", "http://fakenodo/api/deposit/depositions")

    fakenodo_store = DepositionService()
    fakenodo_app = Flask("fakenodo_test")
    fakenodo_app.register_blueprint(create_depositions_blueprint(fakenodo_store))
    fakenodo_client = fakenodo_app.test_client()

    created = fakenodo_client.post(
        "/api/deposit/depositions",
        json={"metadata": {"title": "Published dataset"}},
    )
    assert created.status_code == 201
    deposition_id = created.json["id"]
    uploaded = fakenodo_client.post(
        f"/api/deposit/depositions/{deposition_id}/files",
        data={"file": (io.BytesIO(b"model contents"), "model.uvl")},
    )
    assert uploaded.status_code == 201
    published = fakenodo_client.post(f"/api/deposit/depositions/{deposition_id}/actions/publish")
    assert published.status_code == 202
    record_url = f"/api/deposit/depositions/{deposition_id}"
    before_record = fakenodo_client.get(record_url).json
    api_calls = []

    def fake_request(method, url, **kwargs):
        path = urlsplit(url).path
        api_calls.append((method, path))
        response = fakenodo_client.open(path, method=method, json=kwargs.get("json"))
        return SimpleNamespace(status_code=response.status_code, json=response.get_json)

    monkeypatch.setattr(
        "app.features.dataset.services.requests.post",
        lambda url, **kwargs: fake_request("POST", url, **kwargs),
    )
    monkeypatch.setattr(
        "app.features.dataset.services.requests.put",
        lambda url, **kwargs: fake_request("PUT", url, **kwargs),
    )

    user_id = _signup(test_client)
    with test_client.application.app_context():
        dataset = _make_dataset(user_id, title="Published dataset", doi=published.json["doi"])
        dataset.ds_meta_data.deposition_id = deposition_id
        dataset.ds_meta_data.publication_doi = "https://doi.org/10.1234/old-related"
        hubfile = _attach_file(dataset)
        DataSetRepository().session.commit()
        dataset_id = dataset.id
        original_file_ids = [file.id for file in dataset.files()]

    response = test_client.post(
        f"/dataset/{dataset_id}/edit",
        data={
            "title": "Edited published dataset",
            "desc": "Updated description",
            "tags": "new-tag",
            "publication_doi": "",
            "authors-0-name": "Dataset author",
        },
        follow_redirects=True,
    )

    after_record = fakenodo_client.get(record_url).json
    with fakenodo_store.engine.connect() as connection:
        remote_files = connection.execute(deposits.select().where(deposits.c.id == deposition_id)).one().files
    with test_client.application.app_context():
        dataset = BaseDataSet.query.filter_by(id=dataset_id).one()
        revisions = DataSetRevision.query.filter_by(dataset_id=dataset_id).all()
        assert dataset.ds_meta_data.dataset_doi == before_record["doi"]
        assert dataset.ds_meta_data.version == "v1.1"
        assert [file.id for file in dataset.files()] == original_file_ids == [hubfile.id]
        assert len(revisions) == 1
        assert revisions[0].editor_id == user_id
        assert revisions[0].version == "v1.1"
        assert revisions[0].changes == {
            "title": {"before": "Published dataset", "after": "Edited published dataset"},
            "description": {"before": "Description for Published dataset", "after": "Updated description"},
            "tags": {"before": "tag1,tag2", "after": "new-tag"},
            "publication_doi": {"before": "https://doi.org/10.1234/old-related", "after": None},
            "authors": {
                "before": [],
                "after": [{"name": "Dataset author", "affiliation": None, "orcid": None}],
            },
        }

    assert response.status_code == 200
    assert response.request.path == f"/doi/{published.json['doi']}/"
    assert b'id="dataset_version">v1.1</span>' in response.data
    assert after_record["doi"] == before_record["doi"] == published.json["doi"]
    assert after_record["metadata"]["title"] == "Edited published dataset"
    assert after_record["metadata"]["description"] == "Updated description"
    assert after_record["metadata"]["creators"] == [{"name": "Dataset author"}]
    assert after_record["metadata"]["keywords"] == ["new-tag", "uvlhub"]
    assert after_record["metadata"]["related_identifiers"] == []
    assert api_calls == [
        ("POST", f"{record_url}/actions/edit"),
        ("PUT", record_url),
    ]
    assert remote_files == {
        "model.uvl": {
            "filename": "model.uvl",
            "checksum": f"sha256:{sha256(b'model contents').hexdigest()}",
            "filesize": 14,
        }
    }


@pytest.mark.parametrize("signed_in", [False, True], ids=["anonymous", "non-owner"])
def test_dataset_history_hides_editor_identity_from_visitors(test_client, signed_in):
    user_id = _signup(test_client)
    doi = "10.1234/history"
    edited_at = datetime(2026, 12, 1, 10, 30)
    with test_client.application.app_context():
        dataset = _make_dataset(user_id, title="New title", doi=doi)
        dataset.ds_meta_data.version_minor = 1
        dataset.revisions.append(
            DataSetRevision(
                editor_id=user_id,
                version="v1.1",
                created_at=edited_at,
                changes={"title": {"before": "Old title", "after": "New title"}},
            )
        )
        DataSetRepository().session.commit()

    test_client.get("/logout")
    if signed_in:
        _signup(test_client, email="visitor@example.com")

    response = test_client.get(f"/doi/{doi}/")
    assert response.status_code == 200
    history = BeautifulSoup(response.data, "html.parser").select_one("#dataset_revision_history")
    assert history is not None
    assert history.strong.get_text(strip=True) == "v1.1"
    assert history.time["datetime"] == "2026-12-01T10:30:00Z"
    assert history.dt.get_text(strip=True) == "Title"
    assert _history_values(history) == ["Before Old title", "After New title"]
    assert "Olivia Owner" not in history.get_text(" ", strip=True)
    assert f"User {user_id}" not in history.get_text(" ", strip=True)


def test_unsynchronized_dataset_page_404s_once_the_dataset_has_a_doi(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        dataset_id = _make_dataset(user_id, title="Published", doi="10.1234/published").id

    assert test_client.get(f"/dataset/unsynchronized/{dataset_id}/").status_code == 404


def test_doi_landing_page_renders_the_dataset_and_sets_a_view_cookie(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        _make_dataset(user_id, title="Findable dataset", doi="10.1234/findable")

    response = test_client.get("/doi/10.1234/findable/")
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Findable dataset" in body
    assert "view_cookie" in response.headers.get("Set-Cookie", "")


def test_doi_landing_page_renders_a_dataset_without_tags(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        _make_dataset(user_id, title="Untagged dataset", doi="10.1234/untagged", tags=None)

    response = test_client.get("/doi/10.1234/untagged/")
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Untagged dataset" in body


def test_doi_landing_page_redirects_a_superseded_doi(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        _make_dataset(user_id, title="Findable dataset", doi="10.5678/new")
        DOIMappingRepository().create(dataset_doi_old="10.1234/old", dataset_doi_new="10.5678/new")

    response = test_client.get("/doi/10.1234/old/", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/doi/10.5678/new/")


def test_doi_landing_page_404s_for_an_unknown_doi(test_client):
    assert test_client.get("/doi/10.1234/does-not-exist/").status_code == 404


def test_upload_dataset_rejects_a_form_that_fails_validation(test_client):
    _signup(test_client)

    response = test_client.post("/dataset/upload", data={"title": "", "desc": ""})

    assert response.status_code == 400
    errors = response.get_json()["message"]
    assert "title" in errors
    assert "desc" in errors


@pytest.mark.parametrize("dataset_type, error_field", [("car_data_set", "type"), ("uvl_data_set", "feature_models")])
def test_uvl_upload_rejects_car_datasets_and_csv_files(test_client, dataset_type, error_field):
    _signup(test_client)
    response = test_client.post(
        "/dataset/upload",
        data={
            "title": "Cars",
            "desc": "Description",
            "publication_type": "other",
            "type": dataset_type,
            "feature_models-0-data_set_filename": "cars.csv",
        },
    )

    assert response.status_code == 400
    assert error_field in response.json["message"]


def test_upload_uvl_dataset_persists_file_and_metadata(test_client, monkeypatch, tmp_path):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr("app.features.zenodo.services.ZenodoService.create_new_deposition", lambda *_: {})
    _signup(test_client)
    content = b"features\n    Root\n"
    temporary = test_client.post("/dataset/file/upload", data={"file": (io.BytesIO(content), "model.uvl")})
    assert temporary.status_code == 200

    response = test_client.post(
        "/dataset/upload",
        data={
            "title": "New UVL dataset",
            "desc": "Description",
            "type": "uvl_data_set",
            "publication_type": "other",
            "feature_models-0-data_set_filename": temporary.json["filename"],
            "feature_models-0-publication_type": "article",
            "feature_models-0-version": "1.2",
        },
    )

    assert response.status_code == 200, response.json
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        assert isinstance(dataset, UvlDataSet)
        dataset_id = dataset.id
        feature_model = dataset.feature_models[0]
        assert feature_model.fm_meta_data.publication_type is PublicationType.JOURNAL_ARTICLE
        assert feature_model.fm_meta_data.uvl_version == "1.2"
        path = tmp_path / "uploads" / f"user_{dataset.user_id}" / f"dataset_{dataset.id}" / "model.uvl"
        assert path.read_bytes() == content

    download = test_client.get(f"/dataset/download/{dataset_id}")
    assert download.status_code == 200
    with ZipFile(io.BytesIO(download.data)) as archive:
        assert archive.read(f"dataset_{dataset_id}/model.uvl") == content


@pytest.mark.parametrize("filename", ["notes.txt", "cars.csv"])
def test_temp_file_upload_rejects_anything_that_is_not_uvl(test_client, monkeypatch, tmp_path, filename):
    monkeypatch.chdir(tmp_path)
    _signup(test_client)

    response = test_client.post(
        "/dataset/file/upload",
        data={"file": (io.BytesIO(b"not a model"), filename)},
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == "No valid file"


def test_temp_uvl_file_can_be_uploaded_and_then_deleted(test_client, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _signup(test_client)

    upload = test_client.post(
        "/dataset/file/upload",
        data={"file": (io.BytesIO(b"features\n\tRoot\n"), "model.uvl")},
        content_type="multipart/form-data",
    )
    assert upload.status_code == 200
    filename = upload.get_json()["filename"]
    assert filename == "model.uvl"

    deleted = test_client.post("/dataset/file/delete", json={"file": filename})
    assert deleted.status_code == 200
    assert deleted.get_json()["message"] == "File deleted successfully"

    # The file is gone, so a second delete reports it as missing.
    missing = test_client.post("/dataset/file/delete", json={"file": filename})
    assert missing.status_code == 404
    assert missing.get_json()["error"] == "Error: File not found"


def test_temp_file_delete_redirects_anonymous_visitors_to_login(test_client):
    response = test_client.post("/dataset/file/delete", json={"file": "model.uvl"}, follow_redirects=False)

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_api_lists_every_dataset_with_its_files(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        first = _make_dataset(user_id, title="First dataset", doi="10.1234/first")
        file_id = _attach_file(first, name="file1.uvl", size=2048).id
        _make_dataset(user_id, title="Second dataset")

    response = test_client.get("/api/v1/datasets/")
    payload = response.get_json()

    assert response.status_code == 200
    assert {item["name"] for item in payload["items"]} == {"First dataset", "Second dataset"}

    published = next(item for item in payload["items"] if item["name"] == "First dataset")
    assert published["doi"].endswith("/doi/10.1234/first")
    assert published["files"] == [{"file_id": file_id, "file_name": "file1.uvl", "size": "2.0 KB"}]
    assert "created" in published


def test_dataset_download_counter_counts_every_request_and_is_exposed(test_client, monkeypatch, tmp_path):
    user_id = _signup(test_client)
    doi = "10.1234/statistics"
    with test_client.application.app_context():
        dataset = _make_dataset(user_id, title="Counted dataset", doi=doi)
        dataset.ds_meta_data.authors.append(Author(name="Olivia Owner"))
        _attach_file(dataset)
        dataset_id = dataset.id

    archive_name = f"dataset_{dataset_id}.zip"
    (tmp_path / archive_name).write_bytes(b"archive")
    monkeypatch.setattr(
        "app.features.dataset.routes.dataset_service.build_download_archive",
        lambda _dataset: (str(tmp_path), archive_name),
    )

    page = test_client.get(f"/doi/{doi}/")
    assert page.status_code == 200
    assert b'<span id="dataset_download_count">0</span> downloads' in page.data
    assert b'<span id="dataset_view_count">1</span> unique views' in page.data

    first_download = test_client.get(f"/dataset/download/{dataset_id}")
    assert first_download.status_code == 200
    assert test_client.get(f"/dataset/download/{dataset_id}").status_code == 200

    page_after_downloads = test_client.get(f"/doi/{doi}/")
    assert b'<span id="dataset_download_count">2</span> downloads' in page_after_downloads.data

    api_items = test_client.get("/api/v1/datasets/").get_json()["items"]
    api_dataset = next(item for item in api_items if item["dataset_id"] == dataset_id)
    assert api_dataset["downloads"] == 2
    assert api_dataset["views"] == 1

    explore_results = test_client.post("/explore", json={}).get_json()
    explore_dataset = next(item for item in explore_results if item["id"] == dataset_id)
    assert explore_dataset["downloads"] == 2
    assert explore_dataset["views"] == 1


def test_api_returns_a_single_dataset_or_404(test_client):
    user_id = _signup(test_client)
    with test_client.application.app_context():
        dataset_id = _make_dataset(user_id, title="Only dataset", doi="10.1234/only").id

    found = test_client.get(f"/api/v1/datasets/{dataset_id}")
    assert found.status_code == 200
    assert found.get_json()["dataset_id"] == dataset_id
    assert found.get_json()["name"] == "Only dataset"
    assert found.get_json()["files"] == []

    missing = test_client.get(f"/api/v1/datasets/{dataset_id + 999}")
    assert missing.status_code == 404
    assert missing.get_json()["message"] == "DataSet not found"
