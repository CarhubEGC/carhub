import hashlib
from datetime import datetime, timezone
from pathlib import Path

from splent_framework.seeders.BaseSeeder import BaseSeeder
from werkzeug.datastructures import FileStorage

from app.features.auth.models import User
from app.features.cars.models import CarCsvFile, CarDataSet
from app.features.cars.services import csv_path, read_car_csv
from app.features.dataset.models import Author, DSMetaData, PublicationType

SAMPLE_CAR_TITLE = "Sample car dataset"
SAMPLE_CAR_DOI = "10.1234/car-demo"
SAMPLE_CAR_CSV = Path(__file__).parent / "examples" / "sample-cars.csv"


class CarDataSetSeeder(BaseSeeder):
    priority = 3

    def run(self):
        if DSMetaData.query.filter_by(dataset_doi=SAMPLE_CAR_DOI).first():
            return

        owner = User.query.filter_by(email="user1@example.com").one_or_none()
        if owner is None:
            raise RuntimeError("Seed users before seeding the car dataset.")

        with SAMPLE_CAR_CSV.open("rb") as source:
            filename, content = read_car_csv(FileStorage(stream=source, filename=SAMPLE_CAR_CSV.name))

        dataset = CarDataSet(
            user_id=owner.id,
            ds_meta_data=DSMetaData(
                title=SAMPLE_CAR_TITLE,
                description="Fictional cars with examples of the four supported fuel types.",
                publication_type=PublicationType.NONE,
                dataset_doi=SAMPLE_CAR_DOI,
                publication_date=datetime.now(timezone.utc).date(),
                tags="cars, examples",
                authors=[Author(name="CarHub examples")],
            ),
            csv_file=CarCsvFile(name=filename, checksum=hashlib.md5(content).hexdigest(), size=len(content)),
        )

        written = None
        try:
            self.db.session.add(dataset)
            self.db.session.flush()
            path = csv_path(dataset, filename)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                written = path
                target.write(content)
            self.db.session.commit()
        except Exception:
            self.db.session.rollback()
            if written is not None:
                written.unlink(missing_ok=True)
            raise
