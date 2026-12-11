from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import urlsplit
from zipfile import ZipFile

import pytest
from bs4 import BeautifulSoup
from flask import Flask
from sqlalchemy import select

from app.features.cars.models import CarDataSet
from app.features.cars.services import csv_path
from app.features.cars.tests import CSV, CSV_HEADER, CSV_ROW
from app.features.dataset.models import BaseDataSet, DSMetaData
from fakenodo.database import DepositionService, deposits
from fakenodo.routes import create_depositions_blueprint

pytestmark = pytest.mark.integration


def sign_up(client):
    response = client.post(
        "/signup/", data={"email": "cars@example.com", "name": "Ana", "surname": "Test", "password": "pass1234"}
    )
    assert response.status_code == 302


def upload(client, content):
    return client.post(
        "/cars/upload",
        data={
            "title": "Used cars",
            "desc": "Sample vehicles",
            "tags": "cars",
            "publication_type": "other",
            "csv_file": (BytesIO(content), "cars.csv"),
        },
    )


def test_invalid_csv_does_not_create_dataset_or_files(test_client, monkeypatch, tmp_path):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    sign_up(test_client)

    response = upload(test_client, CSV.replace(b",150,", b",unknown,"))

    assert response.status_code == 400
    assert b"enter an integer" in response.data
    with test_client.application.app_context():
        assert BaseDataSet.query.count() == 0
        assert DSMetaData.query.count() == 0
    assert not (tmp_path / "uploads").exists()


def test_csv_remains_downloadable_when_zenodo_is_unavailable(test_client, monkeypatch, tmp_path):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))

    def unavailable(*_args, **_kwargs):
        raise ConnectionError("Zenodo unavailable")

    monkeypatch.setattr("app.features.zenodo.services.ZenodoService.create_new_deposition", unavailable)
    sign_up(test_client)

    response = upload(test_client, CSV)

    assert response.status_code == 302
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        assert dataset.ds_meta_data.dataset_doi is None
        dataset_id = dataset.id
    assert response.location == f"/dataset/unsynchronized/{dataset_id}/"
    assert test_client.get(response.location).status_code == 200
    assert test_client.get(f"/cars/{dataset_id}/csv").data == CSV


@pytest.fixture
def fakenodo_client(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.delenv("FAKENODO_DB_HOST", raising=False)
    monkeypatch.setenv("ZENODO_API_URL", "http://fakenodo/api/deposit/depositions")
    fake_app = Flask("car_depositions")
    store = DepositionService()
    fake_app.register_blueprint(create_depositions_blueprint(store))
    fake_client = fake_app.test_client()

    def fake_request(method, url, json=None, data=None, files=None, **_):
        if files:
            data = {"file": (BytesIO(files["file"].read()), data["name"])}
        response = fake_client.open(urlsplit(url).path, method=method, json=json, data=data)
        return SimpleNamespace(status_code=response.status_code, json=response.get_json)

    monkeypatch.setattr("app.features.zenodo.services.requests.post", lambda url, **kw: fake_request("POST", url, **kw))
    monkeypatch.setattr("app.features.zenodo.services.requests.get", lambda url, **kw: fake_request("GET", url, **kw))
    monkeypatch.setattr("app.features.zenodo.services.requests.put", lambda url, **kw: fake_request("PUT", url, **kw))
    return store, fake_client


def test_upload_publishes_original_csv_to_fakenodo_and_serves_downloads(test_client, fakenodo_client):
    store, fake_client = fakenodo_client
    sign_up(test_client)
    assert test_client.get("/cars/upload").status_code == 200

    response = upload(test_client, CSV)

    assert response.status_code == 302
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        assert isinstance(dataset, CarDataSet)
        assert not hasattr(dataset, "feature_models")
        assert dataset.get_files_count() == 1
        assert dataset.get_file_total_size() == len(CSV)
        dataset_id = dataset.id
        doi = dataset.ds_meta_data.dataset_doi
        deposition_id = dataset.ds_meta_data.deposition_id
    assert doi.startswith("10.5072/")
    assert response.location == f"/doi/{doi}/"
    page = test_client.get(response.location)
    assert b'id="csv-preview"' in page.data
    assert b"Potencia (CV/HP)" in page.data
    assert b"<td>Seat</td>" in page.data
    assert b"fileViewerModal" not in page.data
    cars = test_client.post("/explore", json={"query": "cars.csv", "dataset_type": "car_data_set"})
    assert [(result["id"], result["type_label"]) for result in cars.json] == [(dataset_id, "Cars")]
    assert test_client.post("/explore", json={"dataset_type": "uvl_data_set"}).json == []
    record = fake_client.get(f"/api/deposit/depositions/{deposition_id}")
    assert record.json["doi"] == doi
    with store.engine.connect() as conn:
        files = conn.scalar(select(deposits.c.files).where(deposits.c.id == deposition_id))
    assert files["cars.csv"]["checksum"] == f"sha256:{sha256(CSV).hexdigest()}"

    api_dataset = test_client.get(f"/api/v1/datasets/{dataset_id}").json
    assert api_dataset["files"][0]["file_name"] == "cars.csv"
    csv_download = test_client.get(f"/cars/{dataset_id}/csv")
    assert csv_download.status_code == 200
    assert "attachment" in csv_download.headers["Content-Disposition"]
    assert csv_download.data == CSV
    archive = test_client.get(f"/dataset/download/{dataset_id}")
    with ZipFile(BytesIO(archive.data)) as zip_file:
        assert zip_file.read(f"dataset_{dataset_id}/cars.csv") == CSV


def test_published_car_metadata_edit_preserves_doi_file_and_history(test_client, fakenodo_client):
    store, fake_client = fakenodo_client
    sign_up(test_client)
    assert upload(test_client, CSV).status_code == 302
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        dataset_id = dataset.id
        doi = dataset.ds_meta_data.dataset_doi
        deposition_id = dataset.ds_meta_data.deposition_id
        original_file = dataset.csv_file.id
    with store.engine.connect() as conn:
        original_remote_files = conn.scalar(select(deposits.c.files).where(deposits.c.id == deposition_id))

    assert test_client.get(f"/dataset/{dataset_id}/edit").status_code == 200
    assert test_client.get(f"/uvl/{dataset_id}/edit").status_code == 404
    related = "https://doi.org/10.1234/car-study"
    edited = test_client.post(
        f"/cars/{dataset_id}/edit",
        data={
            "title": "Updated cars",
            "desc": "Sample vehicles",
            "tags": "cars",
            "authors-0-name": "Test, Ana",
            "publication_doi": related,
        },
        follow_redirects=True,
    )

    assert edited.status_code == 200
    assert edited.request.path == f"/doi/{doi}/"
    assert b'id="dataset_revision_history"' in edited.data
    assert b"Updated cars" in edited.data
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        assert isinstance(dataset, CarDataSet)
        assert dataset.ds_meta_data.dataset_doi == doi
        assert dataset.csv_file.id == original_file
        assert dataset.ds_meta_data.version == "v1.1"
        [revision] = dataset.revisions
        assert revision.editor_id == dataset.user_id
        assert revision.changes == {
            "title": {"before": "Used cars", "after": "Updated cars"},
            "publication_doi": {"before": None, "after": related},
        }

    record = fake_client.get(f"/api/deposit/depositions/{deposition_id}").json
    assert record["doi"] == doi
    assert record["metadata"]["title"] == "Updated cars"
    assert record["metadata"]["related_identifiers"] == [{"identifier": related, "relation": "isSupplementTo"}]
    with store.engine.connect() as conn:
        assert conn.scalar(select(deposits.c.files).where(deposits.c.id == deposition_id)) == original_remote_files
    assert test_client.get(f"/cars/{dataset_id}/csv").data == CSV


def test_preview_is_bounded_and_unavailable_file_still_renders(test_client, fakenodo_client):
    sign_up(test_client)
    row = CSV_ROW.replace("Seat", "<b>Seat</b>")
    response = upload(test_client, (CSV_HEADER + "\n" + (row + "\n") * 11).encode())
    assert response.status_code == 302

    page = test_client.get(response.location)
    preview = BeautifulSoup(page.data, "html.parser").select_one("#csv-preview")
    assert len(preview.select("tbody tr")) == 10
    assert preview.select_one("td").get_text() == "<b>Seat</b>"
    assert preview.select_one("td b") is None
    assert "first 10 rows" in preview.select_one("caption").get_text()
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        csv_path(dataset, dataset.csv_file.name).unlink()

    missing = test_client.get(response.location)
    assert missing.status_code == 200
    assert b"The CSV preview is unavailable" in missing.data
