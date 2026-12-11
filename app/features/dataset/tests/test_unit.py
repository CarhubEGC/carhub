"""Dataset unit tests with mocked persistence and isolated temporary files."""

import hashlib
from datetime import date, datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from flask import Flask
from sqlalchemy import column
from werkzeug.datastructures import FileStorage, MultiDict
from werkzeug.exceptions import Forbidden, NotFound

from app.features.dataset import models as dataset_models
from app.features.dataset import repositories as dataset_repositories
from app.features.dataset import routes
from app.features.dataset import services as dataset_services
from app.features.dataset.forms import DataSetEditForm
from app.features.dataset.models import Author, BaseDataSet, DSMetaData, PublicationType
from app.features.dataset.services import DataSetService, SizeService
from app.features.featuremodel.models import FeatureModel
from app.features.hubfile.models import Hubfile
from app.features.uvl import routes as uvl_routes
from app.features.uvl import seeders
from app.features.uvl import services as uvl_services
from app.features.uvl.forms import DataSetForm, FeatureModelForm
from app.features.uvl.models import UvlDataSet, UvlMetrics
from app.features.uvl.services import UvlDataSetService, calculate_checksum_and_size
from app.features.zenodo import services as zenodo_services

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "size, expected",
    [
        (0, "0 bytes"),
        (512, "512 bytes"),
        (1023, "1023 bytes"),
        (1024, "1.0 KB"),
        (1536, "1.5 KB"),
        (1024**2, "1.0 MB"),
        (5 * 1024**2, "5.0 MB"),
        (1024**3, "1.0 GB"),
    ],
)
def test_get_human_readable_size_picks_the_right_unit(size, expected):
    assert SizeService().get_human_readable_size(size) == expected


def test_calculate_checksum_and_size_matches_file_contents(tmp_path):
    content = b"features\n\tRoot\n"
    uvl = tmp_path / "model.uvl"
    uvl.write_bytes(content)

    checksum, size = calculate_checksum_and_size(str(uvl))

    assert checksum == hashlib.md5(content).hexdigest()
    assert size == len(content)


def test_convert_publication_type_maps_enum_value_to_name():
    assert DataSetForm.convert_publication_type(None, "article") == "JOURNAL_ARTICLE"
    assert DataSetForm.convert_publication_type(None, "datamanagementplan") == "DATA_MANAGEMENT_PLAN"


def test_convert_publication_type_falls_back_to_none_for_unknown_values():
    assert DataSetForm.convert_publication_type(None, "not-a-publication-type") == "NONE"


def test_get_cleaned_publication_type_humanises_the_enum_name():
    dataset = SimpleNamespace(ds_meta_data=SimpleNamespace(publication_type=PublicationType.DATA_MANAGEMENT_PLAN))

    assert BaseDataSet.get_cleaned_publication_type(dataset) == "Data Management Plan"


def test_get_zenodo_url_is_none_without_a_dataset_doi():
    dataset = SimpleNamespace(ds_meta_data=SimpleNamespace(deposition_id=42, dataset_doi=None))

    assert BaseDataSet.get_zenodo_url(dataset) is None


def test_get_zenodo_url_is_none_without_a_deposition_id():
    dataset = SimpleNamespace(ds_meta_data=SimpleNamespace(deposition_id=None, dataset_doi="10.1234/dataset1"))

    assert BaseDataSet.get_zenodo_url(dataset) is None


@pytest.mark.parametrize(
    ("environment", "api_url", "expected"),
    [
        ("production", None, "https://zenodo.org/records/42"),
        ("development", None, "https://sandbox.zenodo.org/records/42"),
        ("development", "http://fakenodo:5000/api/deposit/depositions/", "/fakenodo/records/42"),
        ("development", "https://example.test/api/deposit/depositions", "https://example.test/records/42"),
    ],
)
def test_get_zenodo_url_points_at_the_configured_deposition_record(monkeypatch, environment, api_url, expected):
    monkeypatch.setenv("FLASK_ENV", environment)
    monkeypatch.delenv("ZENODO_API_URL", raising=False)
    if api_url:
        monkeypatch.setenv("ZENODO_API_URL", api_url)
    dataset = SimpleNamespace(ds_meta_data=SimpleNamespace(deposition_id=42, dataset_doi="10.1234/dataset1"))

    assert BaseDataSet.get_zenodo_url(dataset) == expected


def test_files_and_sizes_are_aggregated_across_feature_models():
    dataset = UvlDataSet(
        feature_models=[
            FeatureModel(files=[Hubfile(size=100), Hubfile(size=200)]),
            FeatureModel(files=[Hubfile(size=724)]),
        ]
    )

    assert BaseDataSet.get_files_count(dataset) == 3
    assert BaseDataSet.get_file_total_size(dataset) == 1024
    assert len(dataset.files()) == 3


def test_publication_type_none_is_the_documented_default_value():
    assert PublicationType.NONE.value == "none"
    assert PublicationType("article") is PublicationType.JOURNAL_ARTICLE


@pytest.fixture
def metadata_edit():
    metadata = DSMetaData(title="Original", description="Description", tags=None, version_major=1, version_minor=2)
    metadata.authors = [Author(name="Original author", affiliation=None, orcid=None)]
    dataset = UvlDataSet(id=42, ds_meta_data=metadata)
    form = Mock(spec=DataSetForm)
    form.get_dsmetadata.return_value = {"title": "Original", "description": "Description", "tags": ""}
    form.get_authors.return_value = [{"name": "Original author", "affiliation": "", "orcid": ""}]
    service = DataSetService()
    service.repository = Mock()
    return service, dataset, form


def test_update_metadata_records_title_and_author_changes_in_one_revision(metadata_edit):
    service, dataset, form = metadata_edit
    form.get_dsmetadata.return_value["title"] = "Updated"
    new_author = {"name": "New author", "affiliation": "University", "orcid": None}
    form.get_authors.return_value = [new_author]

    service.update_metadata(dataset, form, editor_id=7)

    assert dataset.ds_meta_data.title == "Updated"
    assert [author.name for author in dataset.ds_meta_data.authors] == ["New author"]
    assert dataset.ds_meta_data.version == "v1.3"
    session = service.repository.session
    session.add.assert_called_once()
    revision = session.add.call_args.args[0]
    assert (revision.dataset_id, revision.editor_id, revision.version) == (42, 7, "v1.3")
    assert revision.changes == {
        "title": {"before": "Original", "after": "Updated"},
        "authors": {
            "before": [{"name": "Original author", "affiliation": None, "orcid": None}],
            "after": [new_author],
        },
    }
    session.commit.assert_called_once_with()


def test_update_metadata_skips_revision_for_unchanged_values(metadata_edit):
    service, dataset, form = metadata_edit

    service.update_metadata(dataset, form, editor_id=7)

    assert dataset.ds_meta_data.version == "v1.2"
    assert service.repository.session.mock_calls == []


def test_update_metadata_rolls_back_and_propagates_commit_failure(metadata_edit):
    service, dataset, form = metadata_edit
    form.get_dsmetadata.return_value["title"] = "Updated"
    session = service.repository.session
    error = RuntimeError("Commit failed")
    session.commit.side_effect = error

    with pytest.raises(RuntimeError) as failure:
        service.update_metadata(dataset, form, editor_id=7)

    assert failure.value is error
    session.rollback.assert_called_once_with()


def test_save_temp_file_preserves_existing_uploads(tmp_path):
    user = SimpleNamespace(temp_folder=lambda: str(tmp_path))
    for filename in ("model.uvl", "model (1).uvl"):
        (tmp_path / filename).write_bytes(b"existing")
    upload = FileStorage(stream=BytesIO(b"new"), filename="model.uvl")

    result = UvlDataSetService().save_temp_file(upload, user)

    assert (result["status"], result["code"], result["filename"]) == ("ok", 200, "model (2).uvl")
    assert (tmp_path / "model (2).uvl").read_bytes() == b"new"
    assert (tmp_path / "model.uvl").read_bytes() == b"existing"
    assert (tmp_path / "model (1).uvl").read_bytes() == b"existing"


def test_save_temp_file_rejects_other_extensions(tmp_path):
    user = SimpleNamespace(temp_folder=Mock(return_value=str(tmp_path)))
    upload = FileStorage(stream=BytesIO(b"data"), filename="model.txt")

    assert UvlDataSetService().save_temp_file(upload, user)["code"] == 400
    user.temp_folder.assert_not_called()


def test_save_temp_file_reports_write_failure(tmp_path):
    user = SimpleNamespace(temp_folder=lambda: str(tmp_path))
    upload = SimpleNamespace(filename="model.uvl", save=Mock(side_effect=OSError("disk full")))

    assert UvlDataSetService().save_temp_file(upload, user) == {
        "status": "error",
        "code": 500,
        "message": "disk full",
    }


@pytest.mark.parametrize("filename,expected_code", [("", 400), ("missing.uvl", 404), ("model.uvl", 200)])
def test_delete_temp_file_only_removes_an_existing_upload(tmp_path, filename, expected_code):
    user = SimpleNamespace(temp_folder=lambda: str(tmp_path))
    model = tmp_path / "model.uvl"
    model.write_bytes(b"features\n\tRoot\n")

    assert UvlDataSetService().delete_temp_file(filename, user)["code"] == expected_code
    assert model.exists() is (expected_code != 200)


def test_build_download_archive_preserves_relative_paths(tmp_path, monkeypatch):
    dataset = SimpleNamespace(user_id=7, id=42)
    source = tmp_path / "uploads" / "user_7" / "dataset_42" / "models"
    source.mkdir(parents=True)
    (source / "model.uvl").write_bytes(b"features\n\tRoot\n")
    archive_dir = tmp_path / "archive"
    archive_dir.mkdir()
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setattr("tempfile.mkdtemp", lambda: str(archive_dir))

    directory, filename = DataSetService().build_download_archive(dataset)

    assert (directory, filename) == (str(archive_dir), "dataset_42.zip")
    with ZipFile(archive_dir / filename) as archive:
        assert archive.namelist() == ["dataset_42/models/model.uvl"]
        assert archive.read("dataset_42/models/model.uvl") == b"features\n\tRoot\n"


@pytest.fixture
def dataset_upload(monkeypatch, tmp_path):
    service = UvlDataSetService()
    dataset = SimpleNamespace(ds_meta_data_id=42, feature_models=[object(), object()])
    zenodo = Mock()
    zenodo.create_new_deposition.return_value = {"id": 71, "conceptrecid": "70"}
    zenodo.get_doi.return_value = "10.5072/example"
    zenodo.publish_deposition.return_value = {"metadata": {"publication_date": "2024-02-21"}}
    monkeypatch.setattr(zenodo_services, "ZenodoService", Mock(return_value=zenodo))
    monkeypatch.setattr(service, "create_from_form", Mock(return_value=dataset))
    monkeypatch.setattr(service, "move_feature_models", Mock())
    monkeypatch.setattr(service, "update_dsmetadata", Mock())
    temp_folder = tmp_path / "uploads"
    temp_folder.mkdir()
    user = SimpleNamespace(temp_folder=lambda: str(temp_folder))
    return service, dataset, zenodo, user, temp_folder


def test_upload_dataset_publishes_files_and_records_doi(dataset_upload):
    service, dataset, zenodo, user, temp_folder = dataset_upload
    form = object()

    assert service.upload_dataset(form, user)["status"] == "ok"

    service.create_from_form.assert_called_once_with(form=form, current_user=user)
    service.move_feature_models.assert_called_once_with(dataset)
    zenodo.create_new_deposition.assert_called_once_with(dataset)
    assert [entry.args for entry in zenodo.upload_file.call_args_list] == [
        (dataset, 71, file) for file in dataset.feature_models
    ]
    zenodo.publish_deposition.assert_called_once_with(71)
    zenodo.get_doi.assert_called_once_with(71)
    assert [entry.kwargs for entry in service.update_dsmetadata.call_args_list] == [
        {"deposition_id": 71},
        {"dataset_doi": "10.5072/example", "publication_date": date(2024, 2, 21)},
    ]
    assert not temp_folder.exists()


def test_upload_dataset_stops_when_local_creation_fails(dataset_upload):
    service, _, zenodo, user, temp_folder = dataset_upload
    service.create_from_form.side_effect = ValueError("Invalid metadata")

    assert service.upload_dataset(object(), user) == {"status": "error", "code": 400, "message": "Invalid metadata"}
    service.move_feature_models.assert_not_called()
    zenodo.create_new_deposition.assert_not_called()
    assert temp_folder.exists()


def test_upload_dataset_preserves_local_upload_when_deposition_creation_fails(dataset_upload):
    service, _, zenodo, user, temp_folder = dataset_upload
    zenodo.create_new_deposition.side_effect = ConnectionError("Zenodo unavailable")

    assert service.upload_dataset(object(), user)["status"] == "ok"
    zenodo.upload_file.assert_not_called()
    service.update_dsmetadata.assert_not_called()
    assert not temp_folder.exists()


def test_upload_dataset_reports_partial_success_when_publishing_fails(dataset_upload):
    service, _, zenodo, user, temp_folder = dataset_upload
    zenodo.publish_deposition.side_effect = ConnectionError("Zenodo unavailable")

    result = service.upload_dataset(object(), user)

    assert (result["status"], result["code"]) == ("partial", 200)
    assert "Zenodo unavailable" in result["message"]
    zenodo.get_doi.assert_not_called()
    service.update_dsmetadata.assert_called_once_with(42, deposition_id=71)
    assert temp_folder.exists()


def test_dataset_forms_extract_metadata_and_authors():
    app = Flask(__name__)
    author_data = {"name": "Ada", "affiliation": "University", "orcid": "0000-0001-2345-6789"}
    data = {"title": "Models", "desc": "Description", "tags": "cars", "authors": [author_data]}
    with app.app_context():
        create_form = DataSetForm(data={**data, "publication_type": "book"}, meta={"csrf": False})
        edit_form = DataSetEditForm(data=data, meta={"csrf": False})

    metadata = {"title": "Models", "description": "Description", "tags": "cars"}
    assert create_form.get_dsmetadata() == {
        **metadata,
        "publication_type": "BOOK",
        "publication_doi": None,
        "dataset_doi": None,
    }
    assert edit_form.get_dsmetadata() == metadata
    assert create_form.get_authors() == edit_form.get_authors() == [author_data]


@pytest.mark.parametrize(
    "submitted, stored, valid",
    [
        (" 10.1234/related ", "10.1234/related", True),
        ("https://doi.org/10.1234/related", "https://doi.org/10.1234/related", True),
        ("", None, True),
        ("javascript://example.org/related", None, False),
        ("not-a-doi", None, False),
    ],
)
def test_related_publication_accepts_doi_or_http_url(submitted, stored, valid):
    with Flask(__name__).app_context():
        form = DataSetEditForm(
            MultiDict({"title": "Cars", "desc": "Description", "authors-0-name": "Ada", "publication_doi": submitted}),
            meta={"csrf": False},
        )
        assert form.validate() is valid
        if valid:
            assert form.get_dsmetadata()["publication_doi"] == stored
        else:
            assert form.publication_doi.errors


def test_feature_model_form_maps_filename_version_and_authors():
    app = Flask(__name__)
    author_data = {"name": "Ada", "affiliation": None, "orcid": None}
    with app.app_context():
        form = FeatureModelForm(data={"data_set_filename": "model.uvl", "version": "1.2", "authors": [author_data]})

    assert form.get_fmmetadata() == {
        "data_set_filename": "model.uvl",
        "title": "",
        "description": "",
        "publication_type": PublicationType.NONE,
        "publication_doi": None,
        "tags": None,
        "uvl_version": "1.2",
    }
    assert form.get_authors() == [author_data]


@pytest.mark.parametrize("edit_status,update_status", [(201, 200), (404, 201), (500, None), (201, 400)])
def test_update_deposition_metadata_only_republishes_successful_edits(monkeypatch, edit_status, update_status):
    service = DataSetService()
    zenodo = Mock(ZENODO_API_URL="https://example.test/depositions", params={}, headers={})
    monkeypatch.setattr(zenodo_services, "ZenodoService", lambda: zenodo)
    http = Mock()
    http.post.return_value.status_code = edit_status
    http.put.return_value.status_code = update_status
    monkeypatch.setattr(dataset_services, "requests", http)
    dataset = UvlDataSet(ds_meta_data=DSMetaData(deposition_id=42, publication_type=PublicationType.BOOK))
    form = Mock()
    form.get_dsmetadata.return_value = {"title": "Models", "description": "Description", "tags": "cars"}
    form.get_authors.return_value = [{"name": "Ada", "affiliation": "University", "orcid": ""}]

    if edit_status == 500 or update_status == 400:
        failure = "edit deposition" if edit_status == 500 else "update deposition metadata"
        with pytest.raises(Exception, match=f"Failed to {failure}"):
            service.update_deposition_metadata(dataset, form)
    else:
        service.update_deposition_metadata(dataset, form)

    url = f"{zenodo.ZENODO_API_URL}/42"
    http.post.assert_called_once_with(f"{url}/actions/edit", params={}, headers={})
    if edit_status == 500:
        http.put.assert_not_called()
    else:
        http.put.assert_called_once_with(
            url,
            params={},
            headers={},
            json={
                "metadata": {
                    "title": "Models",
                    "description": "Description",
                    "upload_type": "publication",
                    "publication_type": "book",
                    "creators": [{"name": "Ada", "affiliation": "University"}],
                    "keywords": ["cars", "uvlhub"],
                    "related_identifiers": [],
                    "access_right": "open",
                    "license": "CC-BY-4.0",
                }
            },
        )
    if edit_status == 201 and update_status == 200:
        zenodo.publish_deposition.assert_called_once_with(42)
    else:
        zenodo.publish_deposition.assert_not_called()


def test_move_feature_models_moves_only_dataset_files(monkeypatch, tmp_path):
    temp = tmp_path / "temporary"
    temp.mkdir()
    (temp / "model.uvl").write_bytes(b"features")
    (temp / "another.uvl").write_bytes(b"other")
    user = SimpleNamespace(id=7, temp_folder=lambda: str(temp))
    model = SimpleNamespace(fm_meta_data=SimpleNamespace(data_set_filename="model.uvl"))
    dataset = SimpleNamespace(id=42, feature_models=[model])
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setattr(uvl_services.AuthenticationService, "get_authenticated_user", lambda self: user)

    UvlDataSetService().move_feature_models(dataset)

    assert (tmp_path / "uploads" / "user_7" / "dataset_42" / "model.uvl").read_bytes() == b"features"
    assert not (temp / "model.uvl").exists()
    assert (temp / "another.uvl").read_bytes() == b"other"


@pytest.fixture
def dataset_route(monkeypatch):
    service = Mock()
    form = Mock()
    user = SimpleNamespace(id=7)
    request = Mock(method="GET", cookies={}, files={})
    monkeypatch.setattr(routes, "dataset_service", service)
    monkeypatch.setattr(uvl_routes, "service", service)
    monkeypatch.setattr(uvl_routes, "DataSetForm", Mock(return_value=form))
    monkeypatch.setattr(uvl_routes, "current_user", user)
    monkeypatch.setattr(uvl_routes, "request", request)
    monkeypatch.setattr(uvl_routes, "render_template", Mock())
    monkeypatch.setattr(uvl_routes, "jsonify", lambda data: data)
    monkeypatch.setattr(routes, "current_user", user)
    monkeypatch.setattr(routes, "request", request)
    monkeypatch.setattr(routes, "render_template", Mock())
    monkeypatch.setattr(routes, "url_for", Mock(side_effect=lambda endpoint, **kwargs: endpoint))
    monkeypatch.setattr(routes, "redirect", Mock(side_effect=lambda url, **kwargs: url))
    monkeypatch.setattr(routes, "flash", Mock())
    monkeypatch.setattr(routes, "make_response", Mock())
    return service, form, user, request


def test_create_dataset_renders_upload_form(dataset_route):
    _, form, _, _ = dataset_route
    assert uvl_routes.create_dataset.__wrapped__() is uvl_routes.render_template.return_value
    uvl_routes.render_template.assert_called_once_with("uvl/upload_dataset.html", form=form)


@pytest.mark.parametrize("valid", [False, True])
def test_upload_dataset_checks_form_before_calling_service(dataset_route, valid):
    service, form, user, _ = dataset_route
    form.validate_on_submit.return_value = valid
    form.errors = {"title": ["Required"]}
    service.upload_dataset.return_value = {"message": "Partial success", "code": 200}

    result = uvl_routes.upload_dataset.__wrapped__()

    if valid:
        assert result == ({"message": "Partial success"}, 200)
        service.upload_dataset.assert_called_once_with(form=form, current_user=user)
    else:
        assert result == ({"message": form.errors}, 400)
        service.upload_dataset.assert_not_called()


@pytest.mark.parametrize("state", ["get", "invalid", "local", "synced", "sync-failed", "forbidden"])
def test_edit_dataset_enforces_ownership_and_reports_sync_outcome(dataset_route, state):
    service, form, user, request = dataset_route
    author = SimpleNamespace(name="Ada", affiliation="University", orcid=None)
    synced = state in ("synced", "sync-failed")
    metadata = SimpleNamespace(
        title="Old",
        description="Description",
        tags="cars",
        authors=[author],
        publication_doi="https://doi.org/10.1234/related",
        dataset_doi="10.5072/example" if synced else None,
        deposition_id=13 if synced else None,
    )
    dataset = SimpleNamespace(id=42, user_id=8 if state == "forbidden" else user.id, ds_meta_data=metadata)
    form_class = Mock(return_value=form)
    request.method = "GET" if state == "get" else "POST"
    form.validate_on_submit.return_value = state != "invalid"
    if state == "sync-failed":
        service.update_deposition_metadata.side_effect = ConnectionError("Zenodo unavailable")
    if state == "forbidden":
        with pytest.raises(Forbidden):
            routes.edit_metadata(dataset, form_class, service)
        service.update_metadata.assert_not_called()
        return

    result = routes.edit_metadata(dataset, form_class, service)

    if state == "get":
        form_class.assert_called_once_with(
            data={
                "title": "Old",
                "desc": "Description",
                "tags": "cars",
                "publication_doi": metadata.publication_doi,
                "authors": [vars(author)],
            }
        )
    if state in ("get", "invalid", "sync-failed"):
        assert result is routes.render_template.return_value
        routes.render_template.assert_called_once_with(
            "dataset/edit_dataset.html", dataset=dataset, form=form, show_zenodo_warning=state == "get"
        )
    if state == "local":
        assert result == "dataset.get_unsynchronized_dataset"
        routes.url_for.assert_called_once_with(result, dataset_id=42)
    if state == "synced":
        assert result == "dataset.subdomain_index"
        routes.url_for.assert_called_once_with(result, doi=metadata.dataset_doi)
    if state == "sync-failed":
        assert routes.flash.call_args.args[1] == "warning"
        assert "Zenodo unavailable" in routes.flash.call_args.args[0]
    if state in ("local", "synced", "sync-failed"):
        service.update_metadata.assert_called_once_with(dataset, form, editor_id=user.id)
    else:
        service.update_metadata.assert_not_called()
    if synced:
        service.update_deposition_metadata.assert_called_once_with(dataset, form)
    else:
        service.update_deposition_metadata.assert_not_called()


def test_list_dataset_renders_both_sets_for_current_user(dataset_route):
    service, _, user, _ = dataset_route

    assert routes.list_dataset.__wrapped__() is routes.render_template.return_value
    service.get_synchronized.assert_called_once_with(user.id)
    service.get_unsynchronized.assert_called_once_with(user.id)
    routes.render_template.assert_called_once_with(
        "dataset/list_datasets.html",
        datasets=service.get_synchronized.return_value,
        local_datasets=service.get_unsynchronized.return_value,
    )


@pytest.mark.parametrize("filename", [None, "model.uvl"])
def test_upload_file_returns_filename_only_after_success(dataset_route, filename):
    service, _, user, request = dataset_route
    file = object()
    request.files = {"file": file}
    result = {"message": "Uploaded" if filename else "Invalid file", "code": 200 if filename else 400}
    if filename:
        result["filename"] = filename
    service.save_temp_file.return_value = result

    assert uvl_routes.upload.__wrapped__() == (
        {key: value for key, value in result.items() if key != "code"},
        result["code"],
    )
    service.save_temp_file.assert_called_once_with(file, user)


def test_delete_file_forwards_filename_and_service_error(dataset_route):
    service, _, user, request = dataset_route
    request.get_json.return_value = {"file": "missing.uvl"}
    service.delete_temp_file.return_value = {"error": "File not found", "code": 404}

    assert uvl_routes.delete.__wrapped__() == ({"error": "File not found"}, 404)
    service.delete_temp_file.assert_called_once_with("missing.uvl", user)


@pytest.mark.parametrize("cookie", [None, "existing"])
def test_download_sends_zip_and_records_cookie(dataset_route, monkeypatch, cookie):
    service, _, user, request = dataset_route
    request.cookies = {"download_cookie": cookie}
    service.build_download_archive.return_value = ("archive-dir", "dataset_42.zip")
    sender = Mock()
    records = Mock()
    monkeypatch.setattr(routes, "send_from_directory", sender)
    monkeypatch.setattr(routes, "DSDownloadRecordService", lambda: records)
    monkeypatch.setattr(routes.uuid, "uuid4", lambda: "generated")

    response = routes.download_dataset(42)

    assert response is routes.make_response.return_value
    service.get_or_404.assert_called_once_with(42)
    service.build_download_archive.assert_called_once_with(service.get_or_404.return_value)
    sender.assert_called_once_with("archive-dir", "dataset_42.zip", as_attachment=True, mimetype="application/zip")
    records.record_download.assert_called_once_with(user, 42, cookie or "generated")
    if cookie:
        response.set_cookie.assert_not_called()
    else:
        response.set_cookie.assert_called_once_with("download_cookie", "generated", max_age=63072000)


@pytest.mark.parametrize("state", ["moved", "missing", "available"])
def test_doi_route_resolves_redirects_and_records_views(dataset_route, monkeypatch, state):
    mapping = Mock()
    metadata = Mock()
    views = Mock()
    mapping.get_new_doi.return_value = "new-doi" if state == "moved" else None
    metadata.filter_by_doi.return_value = SimpleNamespace(data_set=object()) if state == "available" else None
    views.create_cookie.return_value = "viewed"
    monkeypatch.setattr(routes, "doi_mapping_service", mapping)
    monkeypatch.setattr(routes, "dsmetadata_service", metadata)
    monkeypatch.setattr(routes, "ds_view_record_service", views)

    if state == "missing":
        with pytest.raises(NotFound):
            routes.subdomain_index("original-doi")
        views.create_cookie.assert_not_called()
    elif state == "moved":
        assert routes.subdomain_index("original-doi") == "dataset.subdomain_index"
        routes.url_for.assert_called_once_with("dataset.subdomain_index", doi="new-doi")
        routes.redirect.assert_called_once_with("dataset.subdomain_index", code=302)
        metadata.filter_by_doi.assert_not_called()
    else:
        response = routes.subdomain_index("original-doi")
        dataset = metadata.filter_by_doi.return_value.data_set
        views.create_cookie.assert_called_once_with(dataset=dataset)
        routes.render_template.assert_called_once_with("dataset/view_dataset.html", dataset=dataset)
        response.set_cookie.assert_called_once_with("view_cookie", "viewed", max_age=63072000)
    mapping.get_new_doi.assert_called_once_with("original-doi")


@pytest.mark.parametrize("exists", [False, True])
def test_local_dataset_route_only_renders_owned_dataset(dataset_route, exists):
    service, _, user, _ = dataset_route
    dataset = object() if exists else None
    service.get_unsynchronized_dataset.return_value = dataset

    if exists:
        assert routes.get_unsynchronized_dataset.__wrapped__(42) is routes.render_template.return_value
        routes.render_template.assert_called_once_with("dataset/view_dataset.html", dataset=dataset)
    else:
        with pytest.raises(NotFound):
            routes.get_unsynchronized_dataset.__wrapped__(42)
    service.get_unsynchronized_dataset.assert_called_once_with(user.id, 42)


@pytest.mark.parametrize("invalid_file", [False, True])
def test_create_from_form_persists_associations_or_rolls_back(tmp_path, monkeypatch, invalid_file):
    service = UvlDataSetService()
    for dependency in (
        "repository",
        "dsmetadata_repository",
        "fmmetadata_repository",
        "author_repository",
        "feature_model_repository",
        "hubfilerepository",
    ):
        setattr(service, dependency, Mock())
    ds_metadata = SimpleNamespace(id=11, authors=[])
    fm_metadata = SimpleNamespace(id=12, authors=[])
    model = SimpleNamespace(id=13, files=[])
    dataset = SimpleNamespace(id=42)
    service.dsmetadata_repository.create.return_value = ds_metadata
    service.fmmetadata_repository.create.return_value = fm_metadata
    service.feature_model_repository.create.return_value = model
    create = Mock(return_value=dataset)
    monkeypatch.setattr(service, "create", create)
    user = SimpleNamespace(
        id=7,
        profile=SimpleNamespace(name="Ada", surname="Lovelace", affiliation="University", orcid=None),
        temp_folder=lambda: str(tmp_path),
    )
    extra_author = {"name": "Grace", "affiliation": None, "orcid": None}
    feature_model = Mock(data_set_filename=SimpleNamespace(data="model.uvl"))
    feature_model.get_fmmetadata.return_value = {"data_set_filename": "model.uvl"}
    feature_model.get_authors.return_value = [extra_author]
    form = Mock(feature_models=[feature_model])
    form.get_dsmetadata.return_value = {"title": "Models"}
    form.get_authors.return_value = [extra_author]
    content = b"features"
    if invalid_file:
        with pytest.raises(FileNotFoundError):
            service.create_from_form(form, user)
        service.repository.session.rollback.assert_called_once_with()
        service.repository.session.commit.assert_not_called()
        service.hubfilerepository.create.assert_not_called()
    else:
        (tmp_path / "model.uvl").write_bytes(content)
        assert service.create_from_form(form, user) is dataset
        service.repository.session.commit.assert_called_once_with()
        service.repository.session.rollback.assert_not_called()
        service.hubfilerepository.create.assert_called_once_with(
            commit=False,
            name="model.uvl",
            checksum=hashlib.md5(content).hexdigest(),
            size=len(content),
            feature_model_id=13,
        )
        assert model.files == [service.hubfilerepository.create.return_value]
    service.dsmetadata_repository.create.assert_called_once_with(commit=False, title="Models")
    create.assert_called_once_with(commit=False, user_id=7, ds_meta_data_id=11)
    service.feature_model_repository.create.assert_called_once_with(commit=False, data_set_id=42, fm_meta_data_id=12)
    authors = [entry.kwargs for entry in service.author_repository.create.call_args_list]
    assert authors == [
        {"commit": False, "ds_meta_data_id": 11, "name": "Lovelace, Ada", "affiliation": "University", "orcid": None},
        {"commit": False, "ds_meta_data_id": 11, **extra_author},
        {"commit": False, "fm_meta_data_id": 12, **extra_author},
    ]


@pytest.mark.parametrize(
    "method,repository,operation,args,kwargs",
    [
        ("get_synchronized", "repository", "get_synchronized", (7,), {}),
        ("get_unsynchronized", "repository", "get_unsynchronized", (7,), {}),
        ("get_unsynchronized_dataset", "repository", "get_unsynchronized_dataset", (7, 42), {}),
        ("latest_synchronized", "repository", "latest_synchronized", (), {}),
        ("count_synchronized_datasets", "repository", "count_synchronized_datasets", (), {}),
        ("count_authors", "author_repository", "count", (), {}),
        ("count_dsmetadata", "dsmetadata_repository", "count", (), {}),
        ("total_dataset_downloads", "dsdownloadrecord_repository", "total_dataset_downloads", (), {}),
        ("total_dataset_views", "dsviewrecord_repostory", "total_dataset_views", (), {}),
        ("update_dsmetadata", "dsmetadata_repository", "update", (42,), {"title": "New"}),
    ],
)
def test_dataset_service_preserves_repository_inputs(method, repository, operation, args, kwargs):
    service = DataSetService()
    mock_repository = Mock()
    setattr(service, repository, mock_repository)
    expected = getattr(mock_repository, operation)

    assert getattr(service, method)(*args, **kwargs) is expected.return_value
    expected.assert_called_once_with(*args, **kwargs)


@pytest.mark.parametrize("authenticated", [False, True])
def test_record_dataset_download_records_every_request(monkeypatch, authenticated):
    service = dataset_services.DSDownloadRecordService()
    service.repository = Mock()
    create = Mock()
    monkeypatch.setattr(service, "create", create)
    user = SimpleNamespace(id=7, is_authenticated=authenticated)
    user_id = 7 if authenticated else None

    service.record_download(user, 42, "cookie")

    service.repository.find_by_user_dataset_cookie.assert_not_called()
    create.assert_called_once()
    record = create.call_args.kwargs
    assert (record["user_id"], record["dataset_id"], record["download_cookie"]) == (user_id, 42, "cookie")
    assert record["download_date"].tzinfo == timezone.utc


@pytest.mark.parametrize("cookie,exists", [(None, False), ("existing", True)])
def test_dataset_view_cookie_is_reused_and_recorded_once(monkeypatch, cookie, exists):
    service = dataset_services.DSViewRecordService()
    service.repository = Mock()
    service.repository.the_record_exists.return_value = exists
    dataset = UvlDataSet(id=42)
    monkeypatch.setattr(dataset_services, "request", SimpleNamespace(cookies={"view_cookie": cookie}))
    monkeypatch.setattr(dataset_services.uuid, "uuid4", lambda: "generated")

    assert service.create_cookie(dataset) == (cookie or "generated")

    service.repository.the_record_exists.assert_called_once_with(dataset, cookie or "generated")
    if exists:
        service.repository.create_new_record.assert_not_called()
    else:
        service.repository.create_new_record.assert_called_once_with(dataset, "generated")


def test_dataset_metadata_service_returns_repository_result():
    service = dataset_services.DSMetaDataService()
    service.repository = Mock()

    assert service.update(42, title="New") is service.repository.update.return_value
    assert service.filter_by_doi("10.5072/example") is service.repository.filter_by_doi.return_value
    service.repository.update.assert_called_once_with(42, title="New")
    service.repository.filter_by_doi.assert_called_once_with("10.5072/example")


@pytest.mark.parametrize("mapping", [None, SimpleNamespace(dataset_doi_new="new-doi")])
def test_doi_mapping_service_returns_new_doi_when_present(mapping):
    service = dataset_services.DOIMappingService()
    service.repository = Mock()
    service.repository.get_new_doi.return_value = mapping

    assert service.get_new_doi("old-doi") == (mapping.dataset_doi_new if mapping else None)
    service.repository.get_new_doi.assert_called_once_with("old-doi")


def test_dataset_to_dict_exposes_revision_authors_and_download_url(monkeypatch):
    metadata = DSMetaData(
        title="Models",
        description="Description",
        dataset_doi="10.5072/example",
        version_major=1,
        version_minor=2,
        publication_type=PublicationType.BOOK,
        tags="cars,models",
        authors=[Author(name="Ada")],
    )
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    dataset = UvlDataSet(id=42, ds_meta_data=metadata, created_at=created)
    monkeypatch.setattr(BaseDataSet, "get_download_count", lambda self: 3)
    monkeypatch.setattr(BaseDataSet, "get_view_count", lambda self: 5)
    monkeypatch.setenv("DOMAIN", "example.test")
    with Flask(__name__).test_request_context(base_url="https://example.test"):
        result = dataset.to_dict()

    assert dataset.name() == "Models"
    assert repr(dataset) == "DataSet<42>"
    assert result["version"] == "v1.2"
    assert result["authors"] == [{"name": "Ada", "affiliation": None, "orcid": None}]
    assert result["tags"] == ["cars", "models"]
    assert result["download"] == "https://example.test/dataset/download/42"
    assert result["downloads"] == 3
    assert result["views"] == 5
    assert result["url"] == "http://example.test/doi/10.5072/example"
    assert result["created_at_timestamp"] == int(created.timestamp())
    assert result["total_size_in_human_format"] == "0 bytes"


def test_delete_dataset_removes_and_commits_model(monkeypatch):
    db = Mock()
    monkeypatch.setattr(dataset_models, "db", db)
    dataset = UvlDataSet(id=42)

    dataset.delete()

    db.session.delete.assert_called_once_with(dataset)
    db.session.commit.assert_called_once_with()


def test_dataset_model_representations_identify_metrics_and_records():
    assert repr(UvlMetrics(number_of_models="5", number_of_features="50")) == ("UvlMetrics<models=5, features=50>")
    assert "cookie=downloaded" in repr(
        dataset_models.DSDownloadRecord(id=2, dataset_id=42, download_cookie="downloaded")
    )
    assert "cookie=viewed" in repr(dataset_models.DSViewRecord(id=3, dataset_id=42, view_cookie="viewed"))


def test_get_feature_models_delegates_to_subforms():
    model_form = Mock()
    form = SimpleNamespace(feature_models=[model_form])

    assert DataSetForm.get_feature_models(form) == [model_form.get_feature_model.return_value]
    model_form.get_feature_model.assert_called_once_with()


def test_author_service_uses_author_repository():
    assert isinstance(dataset_services.AuthorService().repository, dataset_repositories.AuthorRepository)


@pytest.mark.parametrize(
    "method,arguments,terminal,synced",
    [
        ("get_synchronized", (7,), "all", True),
        ("get_unsynchronized", (7,), "all", False),
        ("get_unsynchronized_dataset", (7, 42), "first", False),
        ("count_synchronized_datasets", (), "count", True),
        ("count_unsynchronized_datasets", (), "count", False),
        ("latest_synchronized", (), "all", True),
    ],
)
def test_dataset_repository_filters_doi_and_owner(method, arguments, terminal, synced):
    repository = dataset_repositories.DataSetRepository()
    query = Mock()
    for operation in ("join", "filter", "order_by", "limit"):
        getattr(query, operation).return_value = query
    repository.model = SimpleNamespace(query=query, created_at=column("created_at"), id=column("id"))

    assert getattr(repository, method)(*arguments) is getattr(query, terminal).return_value
    query.join.assert_called_once_with(DSMetaData)
    conditions = query.filter.call_args.args
    doi = DSMetaData.dataset_doi.isnot(None) if synced else DSMetaData.dataset_doi.is_(None)
    assert conditions[-1].compare(doi)
    if arguments:
        assert conditions[0].compare(BaseDataSet.user_id == 7)
    if len(arguments) == 2:
        assert conditions[1].compare(BaseDataSet.id == 42)
    if method == "latest_synchronized":
        query.limit.assert_called_once_with(5)
        assert str(query.order_by.call_args.args[0]) == "id DESC"
    elif method in ("get_synchronized", "get_unsynchronized"):
        assert str(query.order_by.call_args.args[0]) == "created_at DESC"


def test_dataset_repository_paginates_and_counts_by_owner():
    repository = dataset_repositories.DataSetRepository()
    query = Mock()
    repository.model = SimpleNamespace(query=query)
    filtered = query.filter.return_value
    ordered = filtered.order_by.return_value

    assert repository.paginate_for_user(7, 2, 5) is ordered.paginate.return_value
    ordered.paginate.assert_called_once_with(page=2, per_page=5, error_out=False)
    assert filtered.order_by.call_args.args[0].compare(BaseDataSet.created_at.desc())
    assert repository.count_for_user(7) is filtered.count.return_value
    assert len(query.filter.call_args_list) == 2
    assert all(entry.args[0].compare(BaseDataSet.user_id == 7) for entry in query.filter.call_args_list)


@pytest.mark.parametrize(
    "repository_type,operation,args,filters",
    [
        (dataset_repositories.DSMetaDataRepository, "filter_by_doi", ("doi",), {"dataset_doi": "doi"}),
        (dataset_repositories.DOIMappingRepository, "get_new_doi", ("old",), {"dataset_doi_old": "old"}),
        (
            dataset_repositories.DSDownloadRecordRepository,
            "find_by_user_dataset_cookie",
            (7, 42, "cookie"),
            {"user_id": 7, "dataset_id": 42, "download_cookie": "cookie"},
        ),
    ],
)
def test_dataset_repositories_lookup_records_by_expected_filters(repository_type, operation, args, filters):
    repository = repository_type()
    query = Mock()
    repository.model = SimpleNamespace(query=query)

    assert getattr(repository, operation)(*args) is query.filter_by.return_value.first.return_value
    query.filter_by.assert_called_once_with(**filters)


@pytest.mark.parametrize(
    "repository_type,operation",
    [
        (dataset_repositories.DSDownloadRecordRepository, "total_dataset_downloads"),
        (dataset_repositories.DSViewRecordRepository, "total_dataset_views"),
    ],
)
def test_activity_repositories_return_total_count(repository_type, operation):
    repository = repository_type()
    query = Mock()
    query.count.return_value = 10
    repository.model = SimpleNamespace(query=query)

    assert getattr(repository, operation)() == 10
    query.count.assert_called_once_with()


@pytest.mark.parametrize("authenticated", [False, True])
def test_view_repository_uses_same_identity_for_lookup_and_creation(monkeypatch, authenticated):
    repository = dataset_repositories.DSViewRecordRepository()
    query = Mock()
    repository.model = SimpleNamespace(query=query)
    user = SimpleNamespace(id=7, is_authenticated=authenticated)
    monkeypatch.setattr(dataset_repositories, "current_user", user)
    create = Mock()
    monkeypatch.setattr(repository, "create", create)
    dataset = UvlDataSet(id=42)
    identity = {"user_id": 7 if authenticated else None, "dataset_id": 42, "view_cookie": "cookie"}

    assert repository.the_record_exists(dataset, "cookie") is query.filter_by.return_value.first.return_value
    query.filter_by.assert_called_once_with(**identity)
    assert repository.create_new_record(dataset, "cookie") is create.return_value
    record = create.call_args.kwargs
    assert record.pop("view_date").tzinfo == timezone.utc
    assert record == identity


@pytest.mark.parametrize("users_exist", [False, True])
def test_dataset_seeder_links_files_models_and_owners(monkeypatch, tmp_path, users_exist):
    seeder = seeders.UvlDataSetSeeder()
    query = Mock()
    users = [SimpleNamespace(id=7), SimpleNamespace(id=8)] if users_exist else [None, None]
    query.filter_by.return_value.first.side_effect = users
    monkeypatch.setattr(seeders, "User", SimpleNamespace(query=query))
    monkeypatch.setattr(seeders, "load_dotenv", lambda: None)
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    batches = []

    def seed(items):
        for index, item in enumerate(items, start=1):
            item.id = index
        batches.append(items)
        return items

    monkeypatch.setattr(seeder, "seed", seed)
    if not users_exist:
        with pytest.raises(Exception, match="Users not found"):
            seeder.run()
        assert batches == []
        return

    examples = tmp_path / "app" / "features" / "uvl" / "examples"
    examples.mkdir(parents=True)
    for index in range(1, 13):
        (examples / f"file{index}.uvl").write_bytes(str(index).encode())

    seeder.run()

    metrics, metadata, authors, datasets, model_metadata, model_authors, feature_models, *files = batches
    assert [dataset.user_id for dataset in datasets] == [7, 8, 7, 8]
    assert [dataset.ds_meta_data_id for dataset in datasets] == [entry.id for entry in metadata]
    assert [author.ds_meta_data_id for author in authors] == [entry.id for entry in metadata]
    assert all(entry.uvl_metrics_id == metrics[0].id for entry in datasets)
    assert [model.fm_meta_data_id for model in feature_models] == [entry.id for entry in model_metadata]
    assert [author.fm_meta_data_id for author in model_authors] == [entry.id for entry in model_metadata]
    assert len(files) == 12
    for model, (file,) in zip(feature_models, files):
        dataset = datasets[model.data_set_id - 1]
        destination = tmp_path / "uploads" / f"user_{dataset.user_id}" / f"dataset_{dataset.id}" / file.name
        assert file.feature_model_id == model.id
        assert destination.read_bytes() == (examples / file.name).read_bytes()
        assert file.size == destination.stat().st_size
