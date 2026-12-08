"""Unit tests for the featuremodel feature — pure logic, no Flask app, no DB."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import column, func

from app.features.dataset.models import PublicationType
from app.features.featuremodel import routes
from app.features.featuremodel.models import FeatureModel, FMMetaData, FMMetrics
from app.features.featuremodel.repositories import FeatureModelRepository, FMMetaDataRepository
from app.features.featuremodel.services import FeatureModelService, FMMetaDataService

pytestmark = pytest.mark.unit


def test_feature_model_repr_uses_its_id():
    feature_model = FeatureModel(id=7, data_set_id=1)
    assert repr(feature_model) == "FeatureModel<7>"


def test_fm_meta_data_repr_uses_its_title():
    meta_data = FMMetaData(
        data_set_filename="smart_home.uvl",
        title="Smart Home",
        description="A smart home feature model",
        publication_type=PublicationType.JOURNAL_ARTICLE,
    )
    assert repr(meta_data) == "FMMetaData<Smart Home>"


def test_fm_metrics_repr_reports_both_solver_counts():
    metrics = FMMetrics(solver="12", not_solver="3")
    assert repr(metrics) == "FMMetrics<solver=12, not_solver=3>"


def test_fm_meta_data_keeps_the_publication_type_enum_member():
    meta_data = FMMetaData(
        data_set_filename="car.uvl",
        title="Car",
        description="A car feature model",
        publication_type=PublicationType.BOOK,
    )
    assert meta_data.publication_type is PublicationType.BOOK
    assert meta_data.publication_type.value == "book"


@pytest.mark.parametrize("count,expected", [(None, 0), (3, 3)])
def test_count_feature_models_returns_zero_for_empty_result(count, expected):
    repository = FeatureModelRepository()
    query = Mock()
    model_id = column("id")
    repository.model = SimpleNamespace(query=query, id=model_id)
    query.with_entities.return_value.scalar.return_value = count

    assert repository.count_feature_models() == expected
    assert query.with_entities.call_args.args[0].compare(func.count(model_id))


def test_feature_model_service_returns_repository_and_hubfile_totals():
    service = FeatureModelService()
    service.repository = Mock()
    service.hubfile_service = Mock()
    service.repository.count_feature_models.return_value = 3
    service.hubfile_service.total_hubfile_views.return_value = 8
    service.hubfile_service.total_hubfile_downloads.return_value = 5

    assert service.count_feature_models() == 3
    assert service.total_feature_model_views() == 8
    assert service.total_feature_model_downloads() == 5


def test_metadata_service_uses_feature_model_metadata_repository():
    assert isinstance(FMMetaDataService().repository, FMMetaDataRepository)


def test_index_renders_feature_model_template(monkeypatch):
    render_template = Mock()
    monkeypatch.setattr(routes, "render_template", render_template)

    assert routes.index() is render_template.return_value
    render_template.assert_called_once_with("featuremodel/index.html")
