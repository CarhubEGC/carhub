import logging
import os
import uuid
from datetime import date, datetime, timezone
from typing import Optional

import requests
from flask import request
from splent_framework.services.BaseService import BaseService

from app.features.dataset.models import Author, BaseDataSet, DataSetRevision, DSMetaData, DSViewRecord
from app.features.dataset.repositories import (
    AuthorRepository,
    DataSetRepository,
    DOIMappingRepository,
    DSDownloadRecordRepository,
    DSMetaDataRepository,
    DSViewRecordRepository,
)
from app.features.hubfile.repositories import (
    HubfileDownloadRecordRepository,
    HubfileViewRecordRepository,
)

logger = logging.getLogger(__name__)


class DataSetService(BaseService):
    def __init__(self):
        super().__init__(DataSetRepository())
        self.author_repository = AuthorRepository()
        self.dsmetadata_repository = DSMetaDataRepository()
        self.dsdownloadrecord_repository = DSDownloadRecordRepository()
        self.hubfiledownloadrecord_repository = HubfileDownloadRecordRepository()
        self.dsviewrecord_repostory = DSViewRecordRepository()
        self.hubfileviewrecord_repository = HubfileViewRecordRepository()

    def get_synchronized(self, current_user_id: int) -> BaseDataSet:
        return self.repository.get_synchronized(current_user_id)

    def get_unsynchronized(self, current_user_id: int) -> BaseDataSet:
        return self.repository.get_unsynchronized(current_user_id)

    def get_unsynchronized_dataset(self, current_user_id: int, dataset_id: int) -> BaseDataSet:
        return self.repository.get_unsynchronized_dataset(current_user_id, dataset_id)

    def latest_synchronized(self):
        return self.repository.latest_synchronized()

    def count_synchronized_datasets(self):
        return self.repository.count_synchronized_datasets()

    def count_authors(self) -> int:
        return self.author_repository.count()

    def count_dsmetadata(self) -> int:
        return self.dsmetadata_repository.count()

    def total_dataset_downloads(self) -> int:
        return self.dsdownloadrecord_repository.total_dataset_downloads()

    def total_dataset_views(self) -> int:
        return self.dsviewrecord_repostory.total_dataset_views()

    def create_metadata_from_form(self, form, current_user) -> DSMetaData:
        main_author = {
            "name": f"{current_user.profile.surname}, {current_user.profile.name}",
            "affiliation": current_user.profile.affiliation,
            "orcid": current_user.profile.orcid,
        }
        metadata = self.dsmetadata_repository.create(commit=False, **form.get_dsmetadata())
        for author_data in [main_author] + form.get_authors():
            author = self.author_repository.create(commit=False, ds_meta_data_id=metadata.id, **author_data)
            metadata.authors.append(author)
        return metadata

    def update_dsmetadata(self, id, **kwargs):
        return self.dsmetadata_repository.update(id, **kwargs)

    def update_metadata(self, dataset: BaseDataSet, form, editor_id: int) -> None:
        metadata = dataset.ds_meta_data
        values = form.get_dsmetadata()
        new_authors = form.get_authors()

        changes = {}
        for field in ("title", "description", "tags", "publication_doi"):
            if field not in values:
                continue
            previous = getattr(metadata, field)
            if (previous or "") != (values[field] or ""):
                changes[field] = {"before": previous, "after": values[field]}

        current_authors = [{"name": a.name, "affiliation": a.affiliation, "orcid": a.orcid} for a in metadata.authors]
        if [{key: value or "" for key, value in author.items()} for author in current_authors] != [
            {key: value or "" for key, value in author.items()} for author in new_authors
        ]:
            changes["authors"] = {"before": current_authors, "after": new_authors}

        if not changes:
            return

        for field in changes:
            if field == "authors":
                metadata.authors = [Author(**author_data) for author_data in new_authors]
            else:
                setattr(metadata, field, values[field])

        metadata.version_minor = (metadata.version_minor or 0) + 1
        try:
            self.repository.session.add(
                DataSetRevision(dataset_id=dataset.id, editor_id=editor_id, version=metadata.version, changes=changes)
            )
            self.repository.session.commit()
        except Exception:
            self.repository.session.rollback()
            raise

    def update_deposition_metadata(self, dataset: BaseDataSet, form) -> None:
        from app.features.zenodo.services import ZenodoService

        zenodo = ZenodoService()
        values = form.get_dsmetadata()
        publication_type = dataset.ds_meta_data.publication_type
        creators = [
            {
                "name": author["name"],
                **({"affiliation": author["affiliation"]} if author["affiliation"] else {}),
                **({"orcid": author["orcid"]} if author["orcid"] else {}),
            }
            for author in form.get_authors()
        ]
        tags = values["tags"]
        publication_doi = values.get("publication_doi", dataset.ds_meta_data.publication_doi)
        zenodo_metadata = {
            "title": values["title"],
            "upload_type": "dataset" if publication_type.value == "none" else "publication",
            **({"publication_type": publication_type.value} if publication_type.value != "none" else {}),
            "description": values["description"],
            **(
                {"publication_date": dataset.ds_meta_data.publication_date.isoformat()}
                if getattr(dataset.ds_meta_data, "publication_date", None)
                else {}
            ),
            "creators": creators,
            "keywords": ["uvlhub"] if not tags else tags.split(", ") + ["uvlhub"],
            "related_identifiers": (
                [{"identifier": publication_doi, "relation": "isSupplementTo"}] if publication_doi else []
            ),
            "access_right": "open",
            "license": "CC-BY-4.0",
        }

        edit_url = f"{zenodo.ZENODO_API_URL}/{dataset.ds_meta_data.deposition_id}/actions/edit"
        edit_response = requests.post(edit_url, params=zenodo.params, headers=zenodo.headers)
        publish_after_update = edit_response.status_code != 404
        if publish_after_update and edit_response.status_code != 201:
            raise Exception(f"Failed to edit deposition. Response code: {edit_response.status_code}")

        deposition_url = f"{zenodo.ZENODO_API_URL}/{dataset.ds_meta_data.deposition_id}"
        update_response = requests.put(
            deposition_url,
            params=zenodo.params,
            json={"metadata": zenodo_metadata},
            headers=zenodo.headers,
        )
        if update_response.status_code not in (200, 201):
            raise Exception(f"Failed to update deposition metadata. Response code: {update_response.status_code}")

        if publish_after_update:
            zenodo.publish_deposition(dataset.ds_meta_data.deposition_id)

    def publish_dataset(self, dataset: BaseDataSet, upload_files) -> str | None:
        from app.features.zenodo.services import ZenodoService

        zenodo = ZenodoService()
        try:
            zenodo_data = zenodo.create_new_deposition(dataset) or {}
        except Exception:
            logger.exception("Exception while creating deposition in Zenodo")
            return None

        deposition_id = zenodo_data.get("id")
        if not zenodo_data.get("conceptrecid") or deposition_id is None:
            return None

        try:
            self.update_dsmetadata(dataset.ds_meta_data_id, deposition_id=deposition_id)
            upload_files(zenodo, deposition_id)
            published = zenodo.publish_deposition(deposition_id)
            deposition_doi = zenodo.get_doi(deposition_id)
            publication_metadata = published.get("metadata") if isinstance(published, dict) else None
            publication_date = (
                publication_metadata.get("publication_date") if isinstance(publication_metadata, dict) else None
            )
            try:
                date_published = date.fromisoformat(publication_date) if publication_date else None
            except (TypeError, ValueError):
                date_published = None
            self.update_dsmetadata(
                dataset.ds_meta_data_id,
                dataset_doi=deposition_doi,
                publication_date=(date_published or datetime.now(timezone.utc).date()) if deposition_doi else None,
            )
        except Exception as exc:
            logger.exception("Could not publish deposition %s", deposition_id)
            return f"could not upload files to Zenodo and update DOI: {exc}"
        return None

    def build_download_archive(self, dataset: BaseDataSet) -> tuple[str, str]:
        """Zip the dataset's uploaded files and return ``(zip_path, filename)``.

        ``zip_path`` lives under a fresh tempdir; the caller is responsible for
        sending it (usually via ``send_from_directory``) — Linux keeps the
        inode alive until the response stream drains, so the tempdir can be
        left to OS cleanup.
        """
        import tempfile
        from zipfile import ZipFile

        working_dir = os.getenv("WORKING_DIR", "")
        source_dir = os.path.join(working_dir, "uploads", f"user_{dataset.user_id}", f"dataset_{dataset.id}")
        tmp_dir = tempfile.mkdtemp()
        zip_name = f"dataset_{dataset.id}.zip"
        zip_path = os.path.join(tmp_dir, zip_name)

        with ZipFile(zip_path, "w") as zipf:
            for subdir, _dirs, files in os.walk(source_dir):
                for filename in files:
                    full_path = os.path.join(subdir, filename)
                    relative_path = os.path.relpath(full_path, source_dir)
                    zipf.write(full_path, arcname=os.path.join(zip_name[:-4], relative_path))

        return tmp_dir, zip_name

    def get_uvlhub_doi(self, dataset: BaseDataSet) -> str:
        domain = os.getenv("DOMAIN", "localhost")
        return f"http://{domain}/doi/{dataset.ds_meta_data.dataset_doi}"


class AuthorService(BaseService):
    def __init__(self):
        super().__init__(AuthorRepository())


class DSDownloadRecordService(BaseService):
    def __init__(self):
        super().__init__(DSDownloadRecordRepository())

    def record_download(self, user, dataset_id: int, cookie: str) -> None:
        """Record every download request."""
        from datetime import datetime, timezone

        user_id = user.id if user.is_authenticated else None
        self.create(
            user_id=user_id,
            dataset_id=dataset_id,
            download_date=datetime.now(timezone.utc),
            download_cookie=cookie,
        )


class DSMetaDataService(BaseService):
    def __init__(self):
        super().__init__(DSMetaDataRepository())

    def update(self, id, **kwargs):
        return self.repository.update(id, **kwargs)

    def filter_by_doi(self, doi: str) -> Optional[DSMetaData]:
        return self.repository.filter_by_doi(doi)


class DSViewRecordService(BaseService):
    def __init__(self):
        super().__init__(DSViewRecordRepository())

    def the_record_exists(self, dataset: BaseDataSet, user_cookie: str):
        return self.repository.the_record_exists(dataset, user_cookie)

    def create_new_record(self, dataset: BaseDataSet, user_cookie: str) -> DSViewRecord:
        return self.repository.create_new_record(dataset, user_cookie)

    def create_cookie(self, dataset: BaseDataSet) -> str:

        user_cookie = request.cookies.get("view_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing_record = self.the_record_exists(dataset=dataset, user_cookie=user_cookie)

        if not existing_record:
            self.create_new_record(dataset=dataset, user_cookie=user_cookie)

        return user_cookie


class DOIMappingService(BaseService):
    def __init__(self):
        super().__init__(DOIMappingRepository())

    def get_new_doi(self, old_doi: str) -> str:
        doi_mapping = self.repository.get_new_doi(old_doi)
        if doi_mapping:
            return doi_mapping.dataset_doi_new
        else:
            return None


class SizeService:

    def __init__(self):
        pass

    def get_human_readable_size(self, size: int) -> str:
        if size < 1024:
            return f"{size} bytes"
        elif size < 1024**2:
            return f"{round(size / 1024, 2)} KB"
        elif size < 1024**3:
            return f"{round(size / (1024 ** 2), 2)} MB"
        else:
            return f"{round(size / (1024 ** 3), 2)} GB"
