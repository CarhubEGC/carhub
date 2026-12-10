import unidecode
from splent_framework.repositories.BaseRepository import BaseRepository
from sqlalchemy import or_

from app.features.cars.models import CarCsvFile
from app.features.dataset.models import Author, BaseDataSet, DataSetType, DSMetaData, PublicationType
from app.features.featuremodel.models import FeatureModel, FMMetaData


class ExploreRepository(BaseRepository):
    def __init__(self):
        super().__init__(BaseDataSet)

    def filter(self, query="", sorting="newest", publication_type="any", tags=None, dataset_type="any", **kwargs):
        datasets = (
            self.model.query.join(BaseDataSet.ds_meta_data)
            .outerjoin(DSMetaData.authors)
            .outerjoin(BaseDataSet.feature_models)
            .outerjoin(FeatureModel.fm_meta_data)
            .outerjoin(CarCsvFile, CarCsvFile.id == BaseDataSet.id)
            .filter(DSMetaData.dataset_doi.isnot(None), or_(FMMetaData.id.isnot(None), CarCsvFile.id.isnot(None)))
        )

        columns = (
            DSMetaData.title,
            DSMetaData.description,
            DSMetaData.tags,
            DSMetaData.dataset_doi,
            DSMetaData.publication_doi,
            Author.name,
            Author.affiliation,
            Author.orcid,
            FMMetaData.data_set_filename,
            FMMetaData.title,
            FMMetaData.description,
            FMMetaData.publication_doi,
            FMMetaData.tags,
            CarCsvFile.name,
        )
        words = [word.strip(",.\":'()[]^;!¡¿?") for word in unidecode.unidecode(query).lower().split()]
        matches = [column.ilike(f"%{word}%") for word in words if word for column in columns]
        if matches:
            datasets = datasets.filter(or_(*matches))

        if dataset_type == DataSetType.UVL.value:
            datasets = datasets.filter(BaseDataSet.type.in_([DataSetType.UVL.value, "data_set"]))
        elif dataset_type == DataSetType.CAR.value:
            datasets = datasets.filter(BaseDataSet.type == DataSetType.CAR.value)

        if publication_type != "any":
            matching_type = None
            for member in PublicationType:
                if member.value.lower() == publication_type:
                    matching_type = member
                    break

            if matching_type is not None:
                datasets = datasets.filter(DSMetaData.publication_type == matching_type.name)

        if tags:
            datasets = datasets.filter(or_(*(DSMetaData.tags.ilike(f"%{tag}%") for tag in tags)))

        # Order by created_at
        if sorting == "oldest":
            datasets = datasets.order_by(self.model.created_at.asc())
        else:
            datasets = datasets.order_by(self.model.created_at.desc())

        return datasets.all()
