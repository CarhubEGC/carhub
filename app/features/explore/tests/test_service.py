"""Service-level tests for explore — ExploreService orchestration with a real DB."""

from datetime import datetime

import pytest

from app import db
from app.features.auth.models import User
from app.features.dataset.models import Author, DSMetaData, PublicationType
from app.features.explore.services import ExploreService
from app.features.featuremodel.models import FeatureModel, FMMetaData
from app.features.uvl.models import UvlDataSet, UvlMetrics

pytestmark = pytest.mark.service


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


def _seed_corpus():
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


def _titles(datasets):
    return [dataset.ds_meta_data.title for dataset in datasets]


def test_filter_without_arguments_returns_every_dataset(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreService().filter()) == ["Home Banking", "Car Configurator", "Smart Home"]


def test_filter_returns_nothing_when_the_database_is_empty(test_app, clean_database):
    with test_app.app_context():
        assert ExploreService().filter(query="home") == []


def test_filter_passes_the_query_through_to_the_repository(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreService().filter(query="alice")) == ["Smart Home"]


def test_filter_forwards_sorting_to_the_repository(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        service = ExploreService()
        assert _titles(service.filter(query="home", sorting="oldest")) == ["Smart Home", "Home Banking"]
        assert _titles(service.filter(query="home", sorting="newest")) == ["Home Banking", "Smart Home"]


def test_filter_forwards_publication_type_to_the_repository(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreService().filter(publication_type="book")) == ["Car Configurator"]


def test_filter_forwards_advanced_filters_to_the_repository(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(
            ExploreService().filter(
                author="Alice",
                tags=["iot", "home"],
                date_from="2024-01-01",
                date_to="2024-01-31",
                min_models=2,
            )
        ) == ["Smart Home"]
