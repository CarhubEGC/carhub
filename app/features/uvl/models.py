from sqlalchemy import false, func, or_, select

from app import db
from app.features.dataset.models import BaseDataSet, DataSetType
from app.features.featuremodel.models import FeatureModel, FMMetaData


class UvlMetrics(db.Model):
    __tablename__ = "ds_metrics"

    id = db.Column(db.Integer, primary_key=True)
    number_of_models = db.Column(db.String(120))
    number_of_features = db.Column(db.String(120))

    def __repr__(self):
        return f"UvlMetrics<models={self.number_of_models}, features={self.number_of_features}>"


class UvlDataSet(BaseDataSet):
    type_label = "UVL"
    edit_endpoint = "uvl.edit_dataset"
    files_template = "uvl/dataset_files.html"

    uvl_metrics_id = db.Column(db.Integer, db.ForeignKey("ds_metrics.id"))
    uvl_metrics = db.relationship("UvlMetrics", uselist=False)
    feature_models = db.relationship("FeatureModel", backref="data_set", lazy=True, cascade="all, delete")

    def files(self):
        return [file for feature_model in self.feature_models for file in feature_model.files]

    @classmethod
    def search_content(cls, filters=None):
        query = select(FeatureModel.id).join(FMMetaData).where(FeatureModel.data_set_id == BaseDataSet.id)
        if filters is not None:
            words, identifiers = filters
            columns = (FMMetaData.title, FMMetaData.description, FMMetaData.tags)
            identifier_columns = (FMMetaData.data_set_filename, FMMetaData.publication_doi)
            query = query.where(
                or_(
                    *(column.ilike(f"%{word}%") for word in words for column in columns),
                    *(column.ilike(f"%{word}%") for word in identifiers for column in identifier_columns),
                    false(),
                )
            )
        return query.correlate(BaseDataSet).exists()

    @classmethod
    def search_model_count(cls):
        return (
            select(func.count(FeatureModel.id))
            .where(FeatureModel.data_set_id == BaseDataSet.id)
            .correlate(BaseDataSet)
            .scalar_subquery()
        )

    __mapper_args__ = {
        "polymorphic_identity": DataSetType.UVL.value,
    }
