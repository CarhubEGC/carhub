from unittest.mock import Mock

import pytest

from app.features.public import routes

pytestmark = pytest.mark.unit


def test_home_page_displays_dataset_and_feature_model_totals(monkeypatch):
    datasets = Mock()
    datasets.latest_synchronized.return_value = ["dataset"]
    datasets.count_synchronized_datasets.return_value = 7
    datasets.total_dataset_downloads.return_value = 10
    datasets.total_dataset_views.return_value = 15
    models = Mock()
    models.count_feature_models.return_value = 8
    models.total_feature_model_downloads.return_value = 12
    models.total_feature_model_views.return_value = 20
    render = Mock()
    monkeypatch.setattr(routes, "dataset_service", datasets)
    monkeypatch.setattr(routes, "feature_model_service", models)
    monkeypatch.setattr(routes, "render_template", render)

    assert routes.index() is render.return_value
    render.assert_called_once_with(
        "public/index.html",
        datasets=["dataset"],
        datasets_counter=7,
        feature_models_counter=8,
        total_dataset_downloads=10,
        total_feature_model_downloads=12,
        total_dataset_views=15,
        total_feature_model_views=20,
    )
