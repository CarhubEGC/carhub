"""Unit tests for the zenodo feature — pure logic, no Flask app, no DB.

Covers environment configuration and HTTP request handling with a mocked transport.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.features.dataset.models import PublicationType
from app.features.zenodo import routes, services
from app.features.zenodo.services import ZenodoService

pytestmark = pytest.mark.unit

SANDBOX_URL = "https://sandbox.zenodo.org/api/deposit/depositions"
PRODUCTION_URL = "https://zenodo.org/api/deposit/depositions"


def _service(monkeypatch, **env):
    """Build a ZenodoService with a controlled environment."""
    for key in ("FLASK_ENV", "ZENODO_API_URL", "ZENODO_ACCESS_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return ZenodoService()


def test_development_environment_uses_sandbox_url(monkeypatch):
    service = _service(monkeypatch, FLASK_ENV="development")
    assert service.ZENODO_API_URL == SANDBOX_URL


def test_production_environment_uses_live_url(monkeypatch):
    service = _service(monkeypatch, FLASK_ENV="production")
    assert service.ZENODO_API_URL == PRODUCTION_URL


def test_unknown_environment_falls_back_to_sandbox_url(monkeypatch):
    service = _service(monkeypatch, FLASK_ENV="staging")
    assert service.ZENODO_API_URL == SANDBOX_URL


def test_missing_flask_env_defaults_to_sandbox_url(monkeypatch):
    service = _service(monkeypatch)
    assert service.ZENODO_API_URL == SANDBOX_URL


def test_explicit_api_url_overrides_the_environment_default(monkeypatch):
    service = _service(
        monkeypatch,
        FLASK_ENV="production",
        ZENODO_API_URL="https://example.test/api/deposit/depositions",
    )
    assert service.ZENODO_API_URL == "https://example.test/api/deposit/depositions"


def test_access_token_is_read_from_the_environment(monkeypatch):
    service = _service(monkeypatch, FLASK_ENV="development", ZENODO_ACCESS_TOKEN="s3cr3t")
    assert service.ZENODO_ACCESS_TOKEN == "s3cr3t"
    assert service.params == {"access_token": "s3cr3t"}
    assert service.headers == {"Content-Type": "application/json"}


def test_missing_access_token_leaves_the_param_empty(monkeypatch):
    service = _service(monkeypatch, FLASK_ENV="development")
    assert service.ZENODO_ACCESS_TOKEN is None
    assert service.params == {"access_token": None}


@pytest.mark.parametrize("token", [None, "sandbox-token"])
def test_connection_to_fakenodo_uses_the_configured_url_without_a_token(monkeypatch, token):
    api_url = "http://fakenodo:5000/api/deposit/depositions"
    env = {"ZENODO_API_URL": f"{api_url}/"}
    if token:
        env["ZENODO_ACCESS_TOKEN"] = token
    service = _service(monkeypatch, **env)

    def get(url, *, params, headers):
        assert url == api_url
        assert params == {}
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr("app.features.zenodo.services.requests.get", get)
    assert service.test_connection()


@pytest.fixture
def zenodo_http(monkeypatch):
    service = _service(monkeypatch)
    http = Mock()
    monkeypatch.setattr(services, "requests", http)
    return service, http


@pytest.mark.parametrize(
    "method,verb,suffix,arguments,status,message",
    [
        ("get_all_depositions", "get", "", (), 200, "Failed to get depositions"),
        ("get_deposition", "get", "/42", (42,), 200, "Failed to get deposition"),
        ("publish_deposition", "post", "/42/actions/publish", (42,), 202, "Failed to publish deposition"),
    ],
)
@pytest.mark.parametrize("success", [False, True])
def test_deposition_requests_check_status(zenodo_http, method, verb, suffix, arguments, status, message, success):
    service, http = zenodo_http
    request = getattr(http, verb)
    request.return_value.status_code = status if success else 500
    data = {"id": 42}
    request.return_value.json.return_value = data

    operation = getattr(service, method)
    if success:
        assert operation(*arguments) == data
    else:
        with pytest.raises(Exception, match=message):
            operation(*arguments)

    request.assert_called_once_with(f"{SANDBOX_URL}{suffix}", params=service.params, headers=service.headers)


@pytest.mark.parametrize(
    "publication_type,tags,status,expected_type,keywords",
    [
        (PublicationType.NONE, "", 201, "dataset", ["uvlhub"]),
        (PublicationType.BOOK, "models, cars", 201, "publication", ["models", "cars", "uvlhub"]),
        (PublicationType.NONE, "", 400, "dataset", ["uvlhub"]),
    ],
)
def test_create_deposition_sends_metadata(zenodo_http, publication_type, tags, status, expected_type, keywords):
    service, http = zenodo_http
    authors = [
        SimpleNamespace(name="Ada", affiliation="University", orcid="0000-0001-2345-6789"),
        SimpleNamespace(name="Grace", affiliation=None, orcid=None),
    ]
    metadata = SimpleNamespace(
        title="Models", description="Description", publication_type=publication_type, authors=authors, tags=tags
    )
    dataset = SimpleNamespace(ds_meta_data=metadata)
    http.post.return_value.status_code = status
    http.post.return_value.json.return_value = {"id": 42} if status == 201 else {"message": "Invalid deposition"}

    if status == 201:
        assert service.create_new_deposition(dataset) == {"id": 42}
    else:
        with pytest.raises(Exception, match="Invalid deposition"):
            service.create_new_deposition(dataset)

    expected = {
        "title": "Models",
        "description": "Description",
        "upload_type": expected_type,
        "creators": [vars(authors[0]), {"name": "Grace"}],
        "keywords": keywords,
        "access_right": "open",
        "license": "CC-BY-4.0",
    }
    if expected_type == "publication":
        expected["publication_type"] = publication_type.value
    http.post.assert_called_once_with(
        SANDBOX_URL, params=service.params, json={"metadata": expected}, headers=service.headers
    )


@pytest.mark.parametrize("status", [201, 400])
def test_upload_file_sends_the_uvl_content(zenodo_http, tmp_path, monkeypatch, status):
    service, http = zenodo_http
    directory = tmp_path / "user_7" / "dataset_42"
    directory.mkdir(parents=True)
    (directory / "model.uvl").write_bytes(b"features\n\tRoot\n")
    monkeypatch.setattr(services, "uploads_folder_name", lambda: str(tmp_path))
    user = SimpleNamespace(id=7)
    monkeypatch.setattr(services, "current_user", user)
    dataset = SimpleNamespace(id=42)
    feature_model = SimpleNamespace(fm_meta_data=SimpleNamespace(data_set_filename="model.uvl"))

    def post(url, *, params, data, files):
        assert url == f"{SANDBOX_URL}/42/files"
        assert params == service.params
        assert data == {"name": "model.uvl"}
        assert files["file"].read() == b"features\n\tRoot\n"
        return Mock(status_code=status, **{"json.return_value": {"filename": "model.uvl"}})

    http.post.side_effect = post
    if status == 201:
        assert service.upload_file(dataset, 42, feature_model) == {"filename": "model.uvl"}
    else:
        with pytest.raises(Exception, match="Failed to upload files"):
            service.upload_file(dataset, 42, feature_model, user=user)
    http.post.assert_called_once()


@pytest.mark.parametrize(
    "creation,upload,deletion,failures",
    [(201, 201, 204, []), (400, None, None, ["create"]), (201, 400, 500, ["upload", "delete"])],
)
def test_full_connection_reports_failures_and_removes_test_file(
    zenodo_http, tmp_path, monkeypatch, creation, upload, deletion, failures
):
    service, http = zenodo_http
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setattr(services, "jsonify", lambda data: data)
    http.post.side_effect = [
        Mock(status_code=creation, **{"json.return_value": {"id": 42}}),
        Mock(status_code=upload),
    ]
    http.delete.return_value.status_code = deletion

    result = service.test_full_connection()

    assert result["success"] is (not failures)
    assert len(result["messages"]) == len(failures)
    for action, message in zip(failures, result["messages"]):
        assert message.startswith(f"Failed to {action}")
    if creation == 201:
        assert http.post.call_args.args == (f"{SANDBOX_URL}/42/files",)
        http.delete.assert_called_once_with(f"{SANDBOX_URL}/42", params=service.params)
    else:
        http.post.assert_called_once()
        http.delete.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_get_doi_uses_deposition_metadata(zenodo_http):
    service, http = zenodo_http
    http.get.return_value.status_code = 200
    http.get.return_value.json.return_value = {"doi": "10.5072/example"}

    assert service.get_doi(42) == "10.5072/example"
    http.get.assert_called_once_with(f"{SANDBOX_URL}/42", params=service.params, headers=service.headers)


def test_index_renders_zenodo_template(monkeypatch):
    render_template = Mock()
    monkeypatch.setattr(routes, "render_template", render_template)

    assert routes.index() is render_template.return_value
    render_template.assert_called_once_with("zenodo/index.html")


def test_connection_route_delegates_to_service(monkeypatch):
    service = Mock()
    monkeypatch.setattr(routes, "ZenodoService", Mock(return_value=service))

    assert routes.zenodo_test() is service.test_full_connection.return_value
    service.test_full_connection.assert_called_once_with()
