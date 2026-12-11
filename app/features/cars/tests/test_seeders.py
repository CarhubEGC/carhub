import pytest

from app.features.auth.seeders import AuthSeeder
from app.features.cars.models import CarDataSet
from app.features.cars.seeders import SAMPLE_CAR_CSV, SAMPLE_CAR_DOI, CarDataSetSeeder
from app.features.cars.services import csv_path
from app.features.dataset.models import DSMetaData
from app.features.explore.repositories import ExploreRepository

pytestmark = pytest.mark.integration


def test_car_seeder_creates_one_searchable_example_with_the_original_csv(
    test_app, clean_database, monkeypatch, tmp_path
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    with test_app.app_context():
        AuthSeeder().run()
        seeder = CarDataSetSeeder()
        seeder.run()
        seeder.run()

        dataset = CarDataSet.query.join(CarDataSet.ds_meta_data).filter(DSMetaData.dataset_doi == SAMPLE_CAR_DOI).one()
        assert dataset.ds_meta_data.deposition_id is None
        assert dataset.files() == [dataset.csv_file]
        assert csv_path(dataset, dataset.csv_file.name).read_bytes() == SAMPLE_CAR_CSV.read_bytes()
        assert ExploreRepository().filter(SAMPLE_CAR_CSV.name) == [dataset]
