"""HTTP integration tests for explore via the Flask test client."""

from datetime import datetime

import pytest

from app import db
from app.features.auth.models import User
from app.features.dataset.models import Author, DSMetaData, PublicationType
from app.features.featuremodel.models import FeatureModel, FMMetaData
from app.features.uvl.models import UvlDataSet, UvlMetrics

pytestmark = pytest.mark.integration


def _owner():
    user = User.query.filter_by(email="owner@example.com").first()
    if user is None:
        user = User(email="owner@example.com")
        user.set_password("ownerpass")
        db.session.add(user)
        db.session.flush()
    return user


def _make_dataset(title, description, author_name, tags, created_at, publication_type, models, features):
    ds_meta_data = DSMetaData(
        title=title,
        description=description,
        publication_type=publication_type,
        publication_date=created_at.date(),
        dataset_doi="10.1234/default",
        tags=tags,
    )
    db.session.add(ds_meta_data)
    db.session.flush()
    db.session.add(Author(name=author_name, affiliation="Some University", ds_meta_data_id=ds_meta_data.id))
    dataset = UvlDataSet(
        uvl_metrics=UvlMetrics(number_of_models=str(models), number_of_features=str(features)),
        user_id=_owner().id,
        ds_meta_data_id=ds_meta_data.id,
        created_at=created_at,
    )
    db.session.add(dataset)
    db.session.flush()
    for model_index in range(models):
        fm_meta_data = FMMetaData(
            data_set_filename=f"{title.lower().replace(' ', '_')}_{model_index + 1}.uvl",
            title=title,
            description=description,
            publication_type=publication_type,
            tags=tags,
        )
        db.session.add(fm_meta_data)
        db.session.flush()
        db.session.add(FeatureModel(data_set_id=dataset.id, fm_meta_data_id=fm_meta_data.id))
    db.session.commit()
    return dataset


def _seed_corpus(test_app):
    with test_app.app_context():
        _make_dataset(
            "Smart Home",
            "home automation product line",
            "Alice Doe",
            "iot,home",
            datetime(2024, 1, 1),
            PublicationType.JOURNAL_ARTICLE,
            2,
            20,
        )
        _make_dataset(
            "Car Configurator",
            "vehicle variability",
            "Bob Roe",
            "automotive",
            datetime(2024, 2, 1),
            PublicationType.BOOK,
            5,
            50,
        )
        _make_dataset(
            "Home Banking",
            "finance product line",
            "Carol Poe",
            "finance",
            datetime(2024, 3, 1),
            PublicationType.JOURNAL_ARTICLE,
            3,
            30,
        )


def test_explore_page_renders_the_search_form(test_client):
    response = test_client.get("/explore")
    assert response.status_code == 200
    assert b"<b>Explore</b>" in response.data
    assert b'name="query"' in response.data
    assert b'name="publication_type"' in response.data
    assert b'name="author"' in response.data
    assert b'name="tags"' in response.data
    assert b'name="date_from"' in response.data
    assert b'name="min_models"' in response.data


def test_search_returns_only_the_matching_datasets(test_app, test_client):
    _seed_corpus(test_app)
    response = test_client.post("/explore", json={"query": "alice"})
    assert response.status_code == 200
    payload = response.get_json()
    assert [dataset["title"] for dataset in payload] == ["Smart Home"]
    assert [author["name"] for author in payload[0]["authors"]] == ["Alice Doe"]
    assert payload[0]["tags"] == ["iot", "home"]


def test_search_with_an_empty_payload_returns_every_dataset_newest_first(test_app, test_client):
    _seed_corpus(test_app)
    response = test_client.post("/explore", json={})
    assert response.status_code == 200
    assert [dataset["title"] for dataset in response.get_json()] == [
        "Home Banking",
        "Car Configurator",
        "Smart Home",
    ]


def test_search_honours_sorting_and_publication_type(test_app, test_client):
    _seed_corpus(test_app)

    oldest = test_client.post("/explore", json={"query": "home", "sorting": "oldest"})
    assert [dataset["title"] for dataset in oldest.get_json()] == ["Smart Home", "Home Banking"]

    books = test_client.post("/explore", json={"query": "", "publication_type": "book"})
    assert [dataset["title"] for dataset in books.get_json()] == ["Car Configurator"]


def test_search_returns_an_empty_list_when_nothing_matches(test_app, test_client):
    _seed_corpus(test_app)
    response = test_client.post("/explore", json={"query": "nothingmatchesthis"})
    assert response.status_code == 200
    assert response.get_json() == []


def test_search_without_a_json_body_behaves_like_an_unfiltered_search(test_app, test_client):
    _seed_corpus(test_app)
    response = test_client.post("/explore")
    assert response.status_code == 200
    assert [dataset["title"] for dataset in response.get_json()] == [
        "Home Banking",
        "Car Configurator",
        "Smart Home",
    ]


def test_advanced_filters_are_shareable_and_prefilled_from_the_url(test_app, test_client):
    _seed_corpus(test_app)
    page = test_client.get(
        "/explore?author=Alice&tags=iot&tags=home&date_from=2024-01-01" "&date_to=2024-01-31&min_models=2"
    )
    assert page.status_code == 200
    for value in (b'value="Alice"', b'value="iot, home"', b'value="2024-01-01"', b'value="2"'):
        assert value in page.data

    response = test_client.post(
        "/explore",
        json={
            "author": "Alice",
            "tags": ["iot", "home"],
            "date_from": "2024-01-01",
            "date_to": "2024-01-31",
            "min_models": "2",
        },
    )
    assert [dataset["title"] for dataset in response.get_json()] == ["Smart Home"]


def test_search_rejects_invalid_advanced_filter_values(test_client):
    response = test_client.post("/explore", json={"date_from": "not-a-date"})
    assert response.status_code == 400
    assert response.get_json() == {"error": "date_from must be a valid ISO date"}
