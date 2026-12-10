from flask import url_for

from app import db
from app.features.dataset.services import SizeService


class CarCsvFile(db.Model):
    id = db.Column("dataset_id", db.Integer, db.ForeignKey("base_data_set.id", ondelete="CASCADE"), primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    checksum = db.Column(db.String(120), nullable=False)
    size = db.Column(db.Integer, nullable=False)

    def get_formatted_size(self):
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
