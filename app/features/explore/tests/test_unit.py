from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Query
from werkzeug.datastructures import MultiDict

from app.features.dataset.models import BaseDataSet
from app.features.explore import routes
from app.features.explore.repositories import ExploreRepository
from app.features.explore.services import ExploreService

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "sorting,publication_type,tags,order",
    [("newest", "any", [], "DESC"), ("oldest", "book", ["models"], "ASC"), ("newest", "unknown", [], "DESC")],
)
def test_repository_builds_search_query_without_executing_sql(monkeypatch, sorting, publication_type, tags, order):
    repository = ExploreRepository()
    repository.model = SimpleNamespace(query=Query([BaseDataSet]), created_at=BaseDataSet.created_at)
    result = [object()]

    def all_rows(query):
        compiled = query.statement.compile()
        assert "dataset_doi IS NOT NULL" in str(compiled)
        assert f"created_at {order}" in str(compiled)
        assert "%arbol%" in compiled.params.values()
        assert ("BOOK" in compiled.params.values()) is (publication_type == "book")
        assert ("%models%" in compiled.params.values()) is bool(tags)
        return result

    monkeypatch.setattr(Query, "all", all_rows)
    assert repository.filter("Árbol!", sorting, publication_type, tags) is result


def test_service_passes_filters_to_repository():
    service = ExploreService()
    service.repository = Mock()

    assert service.filter("tree", "oldest", "book", ["models"]) is service.repository.filter.return_value
    service.repository.filter.assert_called_once_with("tree", "oldest", "book", ["models"])


def test_index_preserves_search_query_in_template(monkeypatch):
    render = Mock()
    form = Mock()
    monkeypatch.setattr(
        routes,
        "request",
        SimpleNamespace(
            args=MultiDict(
                [
                    ("query", "tree"),
                    ("dataset_type", "car_data_set"),
                    ("publication_type", "any"),
                    ("sorting", "newest"),
                    ("author", ""),
                    ("date_from", ""),
                    ("date_to", ""),
                    ("min_models", ""),
                    ("max_models", ""),
                ]
            )
        ),
    )
    monkeypatch.setattr(routes, "render_template", render)
    monkeypatch.setattr(routes, "ExploreForm", lambda: form)

    assert routes.index() is render.return_value
    render.assert_called_once_with(
        "explore/index.html",
        form=form,
        dataset_types={"uvl_data_set": "UVL", "car_data_set": "Cars"},
        filters={
            "query": "tree",
            "dataset_type": "car_data_set",
            "publication_type": "any",
            "sorting": "newest",
            "tags": [],
            "author": "",
            "date_from": "",
            "date_to": "",
            "min_models": "",
            "max_models": "",
        },
    )


@pytest.mark.parametrize("payload", [None, {"query": "tree", "sorting": "oldest"}])
def test_search_passes_json_filters_and_serializes_results(monkeypatch, payload):
    service = Mock()
    dataset = Mock()
    dataset.to_dict.return_value = {"id": 42}
    service.filter.return_value = [dataset]
    request = Mock()
    request.get_json.return_value = payload
    monkeypatch.setattr(routes, "request", request)
    monkeypatch.setattr(routes, "explore_service", service)
    monkeypatch.setattr(routes, "jsonify", lambda data: data)

    assert routes.search() == [{"id": 42}]
    request.get_json.assert_called_once_with(silent=True)
    service.filter.assert_called_once_with(**(payload or {}))
