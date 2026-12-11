from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Blueprint, Flask
from sqlalchemy.engine import make_url

import app
from app import feature_loader
from app.features.featuremodel.forms import FeaturemodelForm
from app.features.featuremodel.seeders import FeaturemodelSeeder
from app.features.flamapy.forms import FlamapyForm
from app.features.flamapy.seeders import FlamapySeeder
from app.features.hubfile.forms import HubfileForm
from app.features.hubfile.seeders import HubfileSeeder
from app.features.webhook.forms import WebhookForm
from app.features.webhook.seeders import WebhookSeeder
from app.features.zenodo.forms import ZenodoForm

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "form_class,label",
    [
        (FeaturemodelForm, "Save featuremodel"),
        (FlamapyForm, "Save flamapy"),
        (HubfileForm, "Save hubfile"),
        (WebhookForm, "Save webhook"),
        (ZenodoForm, "Save zenodo"),
    ],
)
def test_default_feature_forms_expose_submit_label(form_class, label):
    with Flask(__name__).app_context():
        form = form_class(meta={"csrf": False})

    assert form.submit.label.text == label


@pytest.mark.parametrize("seeder_class", [FeaturemodelSeeder, FlamapySeeder, HubfileSeeder, WebhookSeeder])
def test_empty_feature_seeders_generate_no_records(monkeypatch, seeder_class):
    seeder = seeder_class()
    seed = Mock()
    monkeypatch.setattr(seeder, "seed", seed)

    seeder.run()

    seed.assert_called_once_with([])


@pytest.mark.parametrize(
    "uri,port,expected",
    [
        ("mysql+pymysql://user:pass@db:3306/project", "61000", 61000),
        ("postgresql://user:pass@db:5432/project", "61000", 5432),
        ("sqlite://", "61000", None),
        ("mysql+pymysql://user:pass@db:3306/project", None, 3306),
    ],
)
def test_mariadb_port_only_rewrites_mysql_urls(monkeypatch, uri, port, expected):
    flask_app = Flask(__name__)
    flask_app.config["SQLALCHEMY_DATABASE_URI"] = uri
    if port is None:
        monkeypatch.delenv("MARIADB_PORT", raising=False)
    else:
        monkeypatch.setenv("MARIADB_PORT", port)

    app._apply_database_port(flask_app)

    actual = make_url(flask_app.config["SQLALCHEMY_DATABASE_URI"])
    assert actual == make_url(uri).set(port=expected)


def test_mariadb_port_rejects_non_integer_values(monkeypatch):
    flask_app = Flask(__name__)
    flask_app.config["SQLALCHEMY_DATABASE_URI"] = "mysql+pymysql://db/project"
    monkeypatch.setenv("MARIADB_PORT", "bad-port")

    with pytest.raises(RuntimeError, match="MARIADB_PORT must be an integer"):
        app._apply_database_port(flask_app)


def test_declared_features_combines_base_and_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(feature_loader, "__file__", str(tmp_path / "app" / "feature_loader.py"))
    assert feature_loader.declared_features("dev") == set()
    (tmp_path / "pyproject.toml").write_text(
        '[tool.splent]\nfeatures = ["dataset"]\nfeatures_dev = ["dataset", "webhook"]\n', encoding="utf-8"
    )

    assert feature_loader.declared_features("dev") == {"dataset", "webhook"}
    assert feature_loader.declared_features("prod") == {"dataset"}


def test_register_features_skips_modules_and_loads_only_declared_packages(monkeypatch):
    flask_app = Flask(__name__)
    flask_app = Flask(__name__)
    blueprint = Blueprint("example", __name__)
    hook = Mock()
    inject = Mock()
    feature = ModuleType("app.features.example")
    config = SimpleNamespace(inject_config=inject)
    feature.init_feature = hook
    feature.blueprint = blueprint
    routes = ModuleType("app.features.example.routes")
    routes.duplicate = blueprint
    modules = {feature.__name__: feature, routes.__name__: routes, f"{feature.__name__}.config": config}

    def import_module(name):
        if name not in modules:
            raise ModuleNotFoundError(name)
        return modules[name]

    monkeypatch.setattr(feature_loader, "declared_features", lambda env: {"example"})
    monkeypatch.setattr(
        feature_loader.pkgutil,
        "iter_modules",
        lambda path: [
            (None, "other", True),
            (None, "script", False),
            (None, "example", True),
        ],
    )
    monkeypatch.setattr(feature_loader.importlib, "import_module", import_module)
    monkeypatch.setitem(feature_loader.sys.modules, routes.__name__, routes)

    feature_loader.register_features(flask_app, env="dev")

    inject.assert_called_once_with(flask_app)
    hook.assert_called_once_with(flask_app)
    assert flask_app.blueprints == {"example": blueprint}
