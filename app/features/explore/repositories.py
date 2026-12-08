import re
from datetime import date, datetime, time, timedelta

import unidecode
from splent_framework.repositories.BaseRepository import BaseRepository
from sqlalchemy import func, or_, select

from app.features.dataset.models import Author, DataSet, DSMetaData, DSMetrics, PublicationType
from app.features.featuremodel.models import FeatureModel, FMMetaData


class ExploreRepository(BaseRepository):
    def __init__(self):
        super().__init__(DataSet)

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
        **kwargs,
    ):
        tags = tags or []
        # Normalize and remove unwanted characters
        normalized_query = unidecode.unidecode(query).lower()
        cleaned_query = re.sub(r'[,.":\'()\[\]^;!¡¿?]', "", normalized_query)

        filters = []
        for word in cleaned_query.split():
            filters.append(DSMetaData.title.ilike(f"%{word}%"))
            filters.append(DSMetaData.description.ilike(f"%{word}%"))
            filters.append(Author.name.ilike(f"%{word}%"))
            filters.append(Author.affiliation.ilike(f"%{word}%"))
            filters.append(Author.orcid.ilike(f"%{word}%"))
            filters.append(FMMetaData.uvl_filename.ilike(f"%{word}%"))
            filters.append(FMMetaData.title.ilike(f"%{word}%"))
            filters.append(FMMetaData.description.ilike(f"%{word}%"))
            filters.append(FMMetaData.publication_doi.ilike(f"%{word}%"))
            filters.append(FMMetaData.tags.ilike(f"%{word}%"))
            filters.append(DSMetaData.tags.ilike(f"%{word}%"))

        datasets = (
            self.model.query.join(DataSet.ds_meta_data)
            .join(DSMetaData.authors)
            .join(DataSet.feature_models)
            .join(FeatureModel.fm_meta_data)
            .filter(or_(*filters))
            .filter(DSMetaData.dataset_doi.isnot(None))  # Exclude datasets with empty dataset_doi
        )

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
            .where(FeatureModel.data_set_id == DataSet.id)
            .correlate(DataSet)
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
