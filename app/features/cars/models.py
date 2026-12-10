from flask import url_for
from sqlalchemy import false, or_, select

from app import db
from app.features.dataset.models import BaseDataSet, DataSetType


class CarCsvFile(db.Model):
    id = db.Column("dataset_id", db.Integer, db.ForeignKey("base_data_set.id", ondelete="CASCADE"), primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    checksum = db.Column(db.String(120), nullable=False)
    size = db.Column(db.Integer, nullable=False)

    def get_formatted_size(self):
        from app.features.dataset.services import SizeService

        return SizeService().get_human_readable_size(self.size)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "checksum": self.checksum,
            "size_in_bytes": self.size,
            "size_in_human_format": self.get_formatted_size(),
            "url": url_for("cars.download_csv", dataset_id=self.id, _external=True),
        }


class CarDataSet(BaseDataSet):
    type_label = "Cars"
    edit_endpoint = "cars.edit_dataset"
    files_template = "cars/dataset_files.html"
    preview_template = "cars/dataset_preview.html"

    __mapper_args__ = {
        "polymorphic_identity": DataSetType.CAR.value,
    }

    csv_file = db.relationship("CarCsvFile", uselist=False, cascade="all, delete-orphan")

    def files(self):
        return [self.csv_file] if self.csv_file else []

    def csv_preview(self):
        from app.features.cars.services import preview_car_csv

        return preview_car_csv(self)

    @classmethod
    def search_content(cls, filters=None):
        query = select(CarCsvFile.id).where(CarCsvFile.id == BaseDataSet.id)
        if filters is not None:
            _, identifiers = filters
            query = query.where(or_(false(), *(CarCsvFile.name.ilike(f"%{word}%") for word in identifiers)))
        return query.correlate(BaseDataSet).exists()
