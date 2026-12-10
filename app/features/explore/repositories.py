import re
from datetime import date, datetime, time, timedelta

import unidecode
from splent_framework.repositories.BaseRepository import BaseRepository
from sqlalchemy import func, or_, select

from app.features.cars.models import CarCsvFile
from app.features.dataset.models import Author, BaseDataSet, DataSetType, DSMetaData, PublicationType
from app.features.featuremodel.models import FeatureModel, FMMetaData


class ExploreRepository(BaseRepository):
    def __init__(self):
        super().__init__(BaseDataSet)

    @staticmethod
    def _parse_date(value, name):
        if not value:
            return None
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{name} must be a valid ISO date") from error

    @staticmethod
    def _parse_count(value, name):
        if value in (None, ""):
            return None
        try:
            count = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{name} must be a whole number") from error
        if count < 0:
            raise ValueError(f"{name} cannot be negative")
        return count

    def filter(
        self,
        query="",
        sorting="newest",
        publication_type="any",
        tags=None,
        author="",
        date_from="",
        date_to="",
        min_models=None,
        max_models=None,
        dataset_type="any",
        **kwargs,
    ):
        tags = tags or []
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
            Author.name,
            Author.affiliation,
            Author.orcid,
            FMMetaData.title,
            FMMetaData.description,
            FMMetaData.tags,
        )
        identifiers = (
            DSMetaData.dataset_doi,
            DSMetaData.publication_doi,
            FMMetaData.data_set_filename,
            FMMetaData.publication_doi,
            CarCsvFile.name,
        )
        normalized_query = unidecode.unidecode(query).lower()
        words = re.sub(r'[,.":\'()\[\]^;!¡¿?]', "", normalized_query).split()
        identifier_words = [word.strip(",\":'()[]^;!¡¿?") for word in normalized_query.split()]
        matches = [column.ilike(f"%{word}%") for word in words for column in columns]
        matches.extend(column.ilike(f"%{word}%") for word in identifier_words if word for column in identifiers)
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

        author = (author or "").strip()
        if author:
            author_pattern = f"%{author}%"
            datasets = datasets.filter(
                or_(
                    Author.name.ilike(author_pattern),
                    Author.affiliation.ilike(author_pattern),
                    Author.orcid.ilike(author_pattern),
                )
            )

        start_date = self._parse_date(date_from, "date_from")
        end_date = self._parse_date(date_to, "date_to")
        if start_date and end_date and start_date > end_date:
            raise ValueError("date_from cannot be later than date_to")
        if start_date:
            datasets = datasets.filter(self.model.created_at >= datetime.combine(start_date, time.min))
        if end_date:
            datasets = datasets.filter(self.model.created_at < datetime.combine(end_date + timedelta(days=1), time.min))

        minimum_models = self._parse_count(min_models, "min_models")
        maximum_models = self._parse_count(max_models, "max_models")
        if minimum_models is not None and maximum_models is not None and minimum_models > maximum_models:
            raise ValueError("min_models cannot exceed max_models")
        model_count = (
            select(func.count(FeatureModel.id))
            .where(FeatureModel.data_set_id == BaseDataSet.id)
            .correlate(BaseDataSet)
            .scalar_subquery()
        )
        if minimum_models is not None:
            datasets = datasets.filter(model_count >= minimum_models)
        if maximum_models is not None:
            datasets = datasets.filter(model_count <= maximum_models)

        # Order by created_at
        if sorting == "oldest":
            datasets = datasets.order_by(self.model.created_at.asc())
        else:
            datasets = datasets.order_by(self.model.created_at.desc())

        return datasets.all()
