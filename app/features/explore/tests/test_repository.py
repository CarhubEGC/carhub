"""Repository-level tests for explore — the dataset search query against the DB."""

from datetime import date, datetime

import pytest

from app import db
from app.features.auth.models import User
from app.features.cars.models import CarCsvFile, CarDataSet
from app.features.dataset.models import Author, DataSetType, DSMetaData, PublicationType
from app.features.explore.repositories import ExploreRepository
from app.features.featuremodel.models import FeatureModel, FMMetaData
from app.features.uvl.models import UvlDataSet, UvlMetrics

pytestmark = pytest.mark.repository


def _owner():
    user = User.query.filter_by(email="owner@example.com").first()
    if user is None:
        user = User(email="owner@example.com")
        user.set_password("ownerpass")
        db.session.add(user)
        db.session.flush()
    return user


def _make_dataset(
    title,
    description="a description",
    author_name="Anonymous Author",
    author_affiliation="Some University",
    author_orcid=None,
    tags="",
    created_at=None,
    publication_type=PublicationType.JOURNAL_ARTICLE,
    dataset_doi="10.1234/default",
    with_feature_model=True,
    number_of_models=None,
    number_of_features=None,
    feature_model_count=None,
    publication_date=None,
):
    ds_meta_data = DSMetaData(
        title=title,
        description=description,
        publication_type=publication_type,
        dataset_doi=dataset_doi,
        publication_date=publication_date,
        tags=tags,
    )
    db.session.add(ds_meta_data)
    db.session.flush()
    db.session.add(
        Author(
            name=author_name,
            affiliation=author_affiliation,
            orcid=author_orcid,
            ds_meta_data_id=ds_meta_data.id,
        )
    )
    dataset = UvlDataSet(
        uvl_metrics=(
            UvlMetrics(number_of_models=str(number_of_models), number_of_features=str(number_of_features))
            if number_of_models is not None or number_of_features is not None
            else None
        ),
        user_id=_owner().id,
        ds_meta_data_id=ds_meta_data.id,
        created_at=created_at or datetime(2024, 1, 1),
    )
    db.session.add(dataset)
    db.session.flush()
    if with_feature_model:
        model_count = feature_model_count if feature_model_count is not None else number_of_models
        model_count = model_count if model_count is not None else 1
        for model_index in range(model_count):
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
    """Three searchable datasets plus two the query is expected to drop."""
    _make_dataset(
        title="Smart Home",
        description="home automation product line",
        author_name="Alice Doe",
        author_affiliation="Home Research",
        author_orcid="0000-0001-1111-1111",
        tags="iot,home",
        created_at=datetime(2024, 1, 1),
        publication_date=date(2024, 1, 15),
        publication_type=PublicationType.JOURNAL_ARTICLE,
        number_of_models=2,
        number_of_features=20,
    )
    _make_dataset(
        title="Car Configurator",
        description="vehicle variability",
        author_name="Bob Roe",
        author_affiliation="Auto Research",
        author_orcid="0000-0002-2222-2222",
        tags="automotive",
        created_at=datetime(2024, 2, 1),
        publication_date=date(2024, 2, 10),
        publication_type=PublicationType.BOOK,
        number_of_models=5,
        number_of_features=50,
    )
    _make_dataset(
        title="Home Banking",
        description="finance product line",
        author_name="Carol Poe",
        author_affiliation="Finance Research",
        author_orcid="0000-0003-3333-3333",
        tags="finance",
        created_at=datetime(2024, 3, 1),
        publication_date=date(2024, 3, 15),
        publication_type=PublicationType.JOURNAL_ARTICLE,
        number_of_models=5,
        number_of_features=30,
        feature_model_count=3,
    )
    # Never returned: the query requires a non-null dataset_doi.
    _make_dataset(title="Draft Home", dataset_doi=None, created_at=datetime(2024, 4, 1))
    # Never returned: the query inner-joins feature models.
    _make_dataset(title="Modelless Home", with_feature_model=False, created_at=datetime(2024, 5, 1))


def _titles(datasets):
    return [dataset.ds_meta_data.title for dataset in datasets]


def test_blank_query_returns_every_eligible_dataset_newest_first(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        results = ExploreRepository().filter("")
        assert _titles(results) == ["Home Banking", "Car Configurator", "Smart Home"]


def test_explore_finds_published_car_csv_and_filters_both_dataset_types(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        for title, doi, filename in (
            ("Used cars", "10.5072/cars", "inventory.csv"),
            ("Electric cars", "10.5072/electric", "electric.csv"),
            ("Unpublished cars", None, "draft.csv"),
        ):
            metadata = DSMetaData(title=title, description="Vehicles", publication_type=PublicationType.OTHER)
            metadata.dataset_doi = doi
            dataset = CarDataSet(user_id=_owner().id, ds_meta_data=metadata)
            dataset.csv_file = CarCsvFile(name=filename, checksum="checksum", size=30)
            db.session.add(dataset)
        db.session.commit()

        repository = ExploreRepository()
        assert _titles(repository.filter("inventory.csv")) == ["Used cars"]
        assert _titles(repository.filter("10.5072/cars")) == ["Used cars"]
        assert _titles(repository.filter("vehicles", dataset_type=DataSetType.UVL.value)) == []
        assert set(_titles(repository.filter(dataset_type=DataSetType.CAR.value))) == {"Used cars", "Electric cars"}
        filtered = repository.filter(
            "smart_home_1.uvl", dataset_type=DataSetType.UVL.value, author="Alice", min_models=2
        )
        assert _titles(filtered) == ["Smart Home"]
        assert _titles(repository.filter("draft.csv")) == []
        assert _titles(repository.filter("smart_home_1.uvl", dataset_type=DataSetType.UVL.value)) == ["Smart Home"]


def test_whitespace_only_query_behaves_like_a_blank_query(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreRepository().filter("   ")) == ["Home Banking", "Car Configurator", "Smart Home"]


def test_query_narrows_results_to_matching_datasets(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("banking")) == ["Home Banking"]
        assert _titles(repository.filter("home")) == ["Home Banking", "Smart Home"]
        assert _titles(repository.filter("nothingmatchesthis")) == []


def test_query_matches_author_name_case_insensitively(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("alice")) == ["Smart Home"]
        assert _titles(repository.filter("ALICE")) == ["Smart Home"]


def test_query_matches_tags(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreRepository().filter("automotive")) == ["Car Configurator"]


def test_query_is_normalized_for_accents_and_punctuation(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("hóme")) == ["Home Banking", "Smart Home"]
        assert _titles(repository.filter("¿home?!")) == ["Home Banking", "Smart Home"]


def test_multiple_words_are_combined_with_or(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        results = ExploreRepository().filter("banking automotive")
        assert _titles(results) == ["Home Banking", "Car Configurator"]


def test_oldest_sorting_reverses_the_result_order(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("home", sorting="oldest")) == ["Smart Home", "Home Banking"]
        assert _titles(repository.filter("home", sorting="newest")) == ["Home Banking", "Smart Home"]


def test_datasets_without_a_doi_or_a_feature_model_are_never_returned(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("draft")) == []
        assert _titles(repository.filter("modelless")) == []


def test_publication_type_narrows_the_results(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("", publication_type="book")) == ["Car Configurator"]
        assert _titles(repository.filter("", publication_type="article")) == ["Home Banking", "Smart Home"]


def test_unknown_publication_type_is_ignored(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("", publication_type="any")) == _titles(
            repository.filter("", publication_type="not-a-publication-type")
        )


def test_tags_narrow_the_results(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter("", tags=["iot"])) == ["Smart Home"]
        assert _titles(repository.filter("", tags=["automotive", "finance"])) == ["Home Banking", "Car Configurator"]
        assert _titles(repository.filter("", tags=["nonexistent"])) == []


def test_tags_combine_with_the_query(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        # "home" alone matches two datasets; the tag narrows them to one.
        assert _titles(repository.filter("home")) == ["Home Banking", "Smart Home"]
        assert _titles(repository.filter("home", tags=["iot"])) == ["Smart Home"]


@pytest.mark.parametrize(
    "author,expected",
    [
        ("alice doe", ["Smart Home"]),
        ("Auto Research", ["Car Configurator"]),
        ("0000-0003-3333-3333", ["Home Banking"]),
    ],
)
def test_author_filter_matches_name_affiliation_or_orcid(test_app, clean_database, author, expected):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreRepository().filter(author=author)) == expected


def test_date_range_includes_both_selected_days(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        assert _titles(ExploreRepository().filter(date_from="2024-02-10", date_to="2024-02-10")) == ["Car Configurator"]
        assert _titles(ExploreRepository().filter(date_from="2024-02-01", date_to="2024-02-01")) == []
        assert _titles(ExploreRepository().filter(date_from="2024-02-01")) == [
            "Home Banking",
            "Car Configurator",
        ]


def test_model_range_filters_by_attached_feature_model_count_and_feature_range_is_ignored(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        repository = ExploreRepository()
        assert _titles(repository.filter(min_models="2", max_models="3")) == ["Home Banking", "Smart Home"]
        assert _titles(repository.filter(min_models="4")) == ["Car Configurator"]
        assert _titles(repository.filter(min_models="5")) == ["Car Configurator"]
        all_datasets = _titles(repository.filter())
        assert _titles(repository.filter(min_features="30", max_features="50")) == all_datasets


def test_advanced_filters_combine_together(test_app, clean_database):
    with test_app.app_context():
        _seed_corpus()
        results = ExploreRepository().filter(
            tags=["iot", "finance"],
            author="Finance Research",
            date_from="2024-01-01",
            date_to="2024-03-31",
            min_models="2",
            max_models="3",
        )
        assert _titles(results) == ["Home Banking"]


@pytest.mark.parametrize(
    "filters",
    [
        {"date_from": "not-a-date"},
        {"date_from": "2024-03-01", "date_to": "2024-02-01"},
        {"min_models": "many"},
        {"min_models": "4", "max_models": "2"},
    ],
)
def test_invalid_advanced_filter_values_are_rejected(test_app, clean_database, filters):
    with test_app.app_context(), pytest.raises(ValueError):
        ExploreRepository().filter(**filters)
