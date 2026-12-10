"""Unit tests for the hubfile feature — pure logic, no Flask app, no DB."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from sqlalchemy import column, func

from app.features.auth.models import User
from app.features.dataset.models import BaseDataSet
from app.features.featuremodel.models import FeatureModel
from app.features.hubfile import repositories, routes, services
from app.features.hubfile.models import Hubfile, HubfileDownloadRecord, HubfileViewRecord

pytestmark = pytest.mark.unit


def test_formatted_size_reports_raw_bytes_below_one_kilobyte():
    hubfile = Hubfile(name="tiny.uvl", checksum="abc", size=512, feature_model_id=1)
    assert hubfile.get_formatted_size() == "512 bytes"


def test_formatted_size_switches_to_kilobytes_at_the_boundary():
    below = Hubfile(name="a.uvl", checksum="abc", size=1023, feature_model_id=1)
    at = Hubfile(name="b.uvl", checksum="abc", size=1024, feature_model_id=1)
    assert below.get_formatted_size() == "1023 bytes"
    assert at.get_formatted_size() == "1.0 KB"


def test_formatted_size_scales_to_megabytes():
    hubfile = Hubfile(name="big.uvl", checksum="abc", size=5 * 1024**2, feature_model_id=1)
    assert hubfile.get_formatted_size() == "5.0 MB"


def test_hubfile_repr_exposes_the_id():
    hubfile = Hubfile(name="model.uvl", checksum="abc", size=10, feature_model_id=1)
    hubfile.id = 7
    assert repr(hubfile) == "File<7>"


def test_view_record_repr_exposes_the_id():
    record = HubfileViewRecord(file_id=3, view_cookie="cookie-a")
    record.id = 11
    assert repr(record) == "<FileViewRecord 11>"


def test_download_record_repr_exposes_file_and_cookie():
    record = HubfileDownloadRecord(
        file_id=42,
        download_date=datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        download_cookie="cookie-b",
    )
    record.id = 9

    text = repr(record)
    assert "id=9" in text
    assert "file_id=42" in text
    assert "cookie=cookie-b" in text


def test_hubfile_path_and_read_are_scoped_to_its_owner_and_dataset(tmp_path, monkeypatch):
    service = services.HubfileService()
    service.repository = Mock()
    service.repository.get_owner_user_by_hubfile.return_value = SimpleNamespace(id=7)
    service.repository.get_dataset_by_hubfile.return_value = SimpleNamespace(id=42)
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    hubfile = Hubfile(name="model.uvl")
    directory = tmp_path / "uploads" / "user_7" / "dataset_42"
    directory.mkdir(parents=True)

    assert service.directory_for(hubfile) == str(directory)
    assert service.read_text(hubfile) is None
    (directory / hubfile.name).write_text("features", encoding="utf-8")
    assert service.read_text(hubfile) == "features"


def test_hubfile_totals_come_from_record_repositories(monkeypatch):
    service = services.HubfileService()
    service.hubfile_view_record_repository = Mock()
    service.hubfile_view_record_repository.total_hubfile_views.return_value = 10
    downloads = Mock()
    downloads.total_hubfile_downloads.return_value = 5
    monkeypatch.setattr(services, "HubfileDownloadRecordRepository", lambda: downloads)

    assert service.total_hubfile_views() == 10
    assert service.total_hubfile_downloads() == 5


@pytest.mark.parametrize(
    "service_class,action",
    [(services.HubfileDownloadRecordService, "download"), (services.HubfileViewRecordService, "view")],
)
@pytest.mark.parametrize("authenticated,exists", [(False, False), (True, False), (True, True)])
def test_file_activity_is_recorded_once_per_user_file_and_cookie(
    monkeypatch, service_class, action, authenticated, exists
):
    service = service_class()
    service.repository = Mock()
    service.repository.find_by_user_file_cookie.return_value = object() if exists else None
    create = Mock()
    monkeypatch.setattr(service, "create", create)
    user = SimpleNamespace(id=7, is_authenticated=authenticated)
    user_id = user.id if authenticated else None

    getattr(service, f"record_{action}")(user, 42, "cookie")

    service.repository.find_by_user_file_cookie.assert_called_once_with(user_id, 42, "cookie")
    if exists:
        create.assert_not_called()
    else:
        create.assert_called_once()
        record = create.call_args.kwargs
        assert (record["user_id"], record["file_id"], record[f"{action}_cookie"]) == (user_id, 42, "cookie")
        assert record[f"{action}_date"].tzinfo == timezone.utc


@pytest.fixture
def file_route(monkeypatch):
    service = Mock()
    service.get_or_404.return_value = SimpleNamespace(name="model.uvl")
    monkeypatch.setattr(routes, "hubfile_service", service)
    monkeypatch.setattr(routes, "current_user", object())
    monkeypatch.setattr(routes.uuid, "uuid4", lambda: "generated-cookie")
    monkeypatch.setattr(routes, "make_response", Mock())
    monkeypatch.setattr(routes, "jsonify", lambda data: data)
    return service


def test_download_returns_attachment_and_records_activity(monkeypatch, file_route):
    request = SimpleNamespace(cookies={})
    monkeypatch.setattr(routes, "request", request)
    send_file = Mock()
    download_records = Mock()
    monkeypatch.setattr(routes, "send_from_directory", send_file)
    monkeypatch.setattr(routes, "hubfile_download_record_service", download_records)

    response = routes.download_file(42)

    file_route.get_or_404.assert_called_once_with(42)
    send_file.assert_called_once_with(
        directory=file_route.directory_for.return_value, path="model.uvl", as_attachment=True
    )
    routes.make_response.assert_called_once_with(send_file.return_value)
    download_records.record_download.assert_called_once_with(routes.current_user, 42, "generated-cookie")
    response.set_cookie.assert_called_once_with("file_download_cookie", "generated-cookie", max_age=63072000)


@pytest.mark.parametrize("cookie", [None, "existing-cookie"])
def test_view_returns_file_and_reuses_cookie_when_available(monkeypatch, file_route, cookie):
    monkeypatch.setattr(routes, "request", SimpleNamespace(cookies={"view_cookie": cookie}))
    records = Mock()
    monkeypatch.setattr(routes, "hubfile_view_record_service", records)
    file_route.read_text.return_value = "features"

    response = routes.view_file(42)

    data = {"success": True, "content": "features"}
    records.record_view.assert_called_once_with(routes.current_user, 42, cookie or "generated-cookie")
    if cookie:
        assert response == data
        routes.make_response.assert_not_called()
    else:
        routes.make_response.assert_called_once_with(data)
        response.set_cookie.assert_called_once_with("view_cookie", "generated-cookie", max_age=63072000)


@pytest.mark.parametrize(
    "error,status,message", [(None, 404, "File not found"), (OSError("Unreadable"), 500, "Unreadable")]
)
def test_view_does_not_record_missing_or_unreadable_files(monkeypatch, file_route, error, status, message):
    records = Mock()
    monkeypatch.setattr(routes, "hubfile_view_record_service", records)
    file_route.read_text.return_value = None
    file_route.read_text.side_effect = error

    assert routes.view_file(42) == ({"success": False, "error": message}, status)
    records.record_view.assert_not_called()


def test_hubfile_accessors_resolve_parent_objects_and_path(monkeypatch):
    service = Mock()
    monkeypatch.setattr(services, "HubfileService", lambda: service)
    hubfile = Hubfile(id=42, name="model.uvl", checksum="checksum", size=5)

    assert hubfile.get_owner_user() is service.get_owner_user_by_hubfile.return_value
    assert hubfile.get_dataset() is service.get_dataset_by_hubfile.return_value
    assert hubfile.get_path() is service.get_path_by_hubfile.return_value
    service.get_owner_user_by_hubfile.assert_called_once_with(hubfile)
    service.get_dataset_by_hubfile.assert_called_once_with(hubfile)
    service.get_path_by_hubfile.assert_called_once_with(hubfile)
    with Flask(__name__).test_request_context(base_url="https://example.test"):
        assert hubfile.to_dict() == {
            "id": 42,
            "name": "model.uvl",
            "checksum": "checksum",
            "size_in_bytes": 5,
            "size_in_human_format": "5 bytes",
            "url": "https://example.test/file/download/42",
        }


@pytest.mark.parametrize(
    "method,model,joins",
    [
        ("get_owner_user_by_hubfile", User, [BaseDataSet, FeatureModel, Hubfile]),
        ("get_dataset_by_hubfile", BaseDataSet, [FeatureModel, Hubfile]),
    ],
)
def test_hubfile_repository_looks_up_parent_for_specific_file(monkeypatch, method, model, joins):
    repository = repositories.HubfileRepository()
    db = Mock()
    monkeypatch.setattr(repositories, "db", db)
    query = db.session.query.return_value
    query.join.return_value = query

    assert getattr(repository, method)(Hubfile(id=42)) is query.filter.return_value.first.return_value
    db.session.query.assert_called_once_with(model)
    assert [entry.args[0] for entry in query.join.call_args_list] == joins
    assert query.filter.call_args.args[0].compare(Hubfile.id == 42)


@pytest.mark.parametrize(
    "repository_class,total,cookie_field",
    [
        (repositories.HubfileViewRecordRepository, "total_hubfile_views", "view_cookie"),
        (repositories.HubfileDownloadRecordRepository, "total_hubfile_downloads", "download_cookie"),
    ],
)
def test_hubfile_activity_repository_counts_and_filters_records(repository_class, total, cookie_field):
    repository = repository_class()
    query = Mock()
    repository.model = SimpleNamespace(query=query, id=column("id"))
    query.with_entities.return_value.scalar.return_value = None

    assert getattr(repository, total)() == 0
    assert query.with_entities.call_args.args[0].compare(func.count(repository.model.id))
    assert repository.find_by_user_file_cookie(7, 42, "cookie") is query.filter_by.return_value.first.return_value
    query.filter_by.assert_called_once_with(user_id=7, file_id=42, **{cookie_field: "cookie"})
