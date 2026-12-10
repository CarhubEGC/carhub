from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import urlsplit
from zipfile import ZipFile

import pytest
from flask import Flask
from sqlalchemy import select

from app.features.cars.tests import CSV
from app.features.dataset.models import BaseDataSet, CarDataSet, DSMetaData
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


def test_upload_publishes_original_csv_to_fakenodo_and_serves_downloads(test_client, monkeypatch, tmp_path):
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
    sign_up(test_client)
    assert test_client.get("/cars/upload").status_code == 200

    response = upload(test_client, CSV)

    assert response.status_code == 302
    with test_client.application.app_context():
        dataset = BaseDataSet.query.one()
        assert isinstance(dataset, CarDataSet)
        assert dataset.feature_models == []
        assert dataset.get_files_count() == 1
        assert dataset.get_file_total_size() == len(CSV)
        dataset_id = dataset.id
        doi = dataset.ds_meta_data.dataset_doi
        deposition_id = dataset.ds_meta_data.deposition_id
    assert doi.startswith("10.5072/")
    assert response.location == f"/doi/{doi}/"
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
