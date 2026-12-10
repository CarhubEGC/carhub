import hashlib
import logging
import os
import shutil

from app.features.auth.services import AuthenticationService
from app.features.dataset.models import UvlDataSet
from app.features.dataset.services import DataSetService
from app.features.featuremodel.repositories import FeatureModelRepository, FMMetaDataRepository
from app.features.hubfile.repositories import HubfileRepository

logger = logging.getLogger(__name__)


def calculate_checksum_and_size(file_path):
    file_size = os.path.getsize(file_path)
    with open(file_path, "rb") as file:
        content = file.read()
        hash_md5 = hashlib.md5(content).hexdigest()
        return hash_md5, file_size


class UvlDataSetService(DataSetService):
    def __init__(self):
        super().__init__()
        self.feature_model_repository = FeatureModelRepository()
        self.fmmetadata_repository = FMMetaDataRepository()
        self.hubfilerepository = HubfileRepository()

    def move_feature_models(self, dataset: UvlDataSet):
        current_user = AuthenticationService().get_authenticated_user()
        source_dir = current_user.temp_folder()

        working_dir = os.getenv("WORKING_DIR", "")
        dest_dir = os.path.join(working_dir, "uploads", f"user_{current_user.id}", f"dataset_{dataset.id}")

        os.makedirs(dest_dir, exist_ok=True)

        for feature_model in dataset.feature_models:
            data_set_filename = feature_model.fm_meta_data.data_set_filename
            shutil.move(os.path.join(source_dir, data_set_filename), dest_dir)

    def create_from_form(self, form, current_user) -> UvlDataSet:
        try:
            dsmetadata = self.create_metadata_from_form(form, current_user)
            dataset = self.create(commit=False, user_id=current_user.id, ds_meta_data_id=dsmetadata.id)

            for feature_model in form.feature_models:
                data_set_filename = feature_model.data_set_filename.data
                fmmetadata = self.fmmetadata_repository.create(commit=False, **feature_model.get_fmmetadata())
                for author_data in feature_model.get_authors():
                    author = self.author_repository.create(commit=False, fm_meta_data_id=fmmetadata.id, **author_data)
                    fmmetadata.authors.append(author)

                fm = self.feature_model_repository.create(
                    commit=False, data_set_id=dataset.id, fm_meta_data_id=fmmetadata.id
                )

                # associated files in feature model
                file_path = os.path.join(current_user.temp_folder(), data_set_filename)
                checksum, size = calculate_checksum_and_size(file_path)

                file = self.hubfilerepository.create(
                    commit=False, name=data_set_filename, checksum=checksum, size=size, feature_model_id=fm.id
                )
                fm.files.append(file)
            self.repository.session.commit()
        except Exception as exc:
            logger.info(f"Exception creating dataset from form...: {exc}")
            self.repository.session.rollback()
            raise exc
        return dataset

    def save_temp_file(self, file, current_user) -> dict:
        """Persist an uploaded UVL or CSV file under the current user's temp folder.

        Disambiguates collisions by appending ``" (n)"`` until the name is
        free. Returns a result dict the route turns into JSON.
        """
        if not file or (not file.filename.endswith(".uvl") and not file.filename.endswith(".csv")):
            return {"status": "error", "code": 400, "message": "No valid file"}

        temp_folder = current_user.temp_folder()
        os.makedirs(temp_folder, exist_ok=True)

        filename = file.filename
        target = os.path.join(temp_folder, filename)
        if os.path.exists(target):
            base, ext = os.path.splitext(filename)
            i = 1
            while os.path.exists(os.path.join(temp_folder, f"{base} ({i}){ext}")):
                i += 1
            filename = f"{base} ({i}){ext}"
            target = os.path.join(temp_folder, filename)

        try:
            file.save(target)
        except Exception as exc:
            return {"status": "error", "code": 500, "message": str(exc)}

        return {
            "status": "ok",
            "code": 200,
            "message": "File uploaded and validated successfully",
            "filename": filename,
        }

    def delete_temp_file(self, filename: str, current_user) -> dict:
        """Remove a previously-uploaded file from the user's temp folder."""
        if not filename:
            return {"status": "error", "code": 400, "error": "Error: filename missing"}
        target = os.path.join(current_user.temp_folder(), filename)
        if not os.path.exists(target):
            return {"status": "error", "code": 404, "error": "Error: File not found"}
        os.remove(target)
        return {"status": "ok", "code": 200, "message": "File deleted successfully"}

    def upload_dataset(self, form, current_user) -> dict:
        """End-to-end dataset upload: persist locally, push to Zenodo, clean up.

        Returns a result dict with ``status`` ("ok" | "partial" | "error") and a
        ``message`` summarising what happened. The route layer only needs to
        translate that into a JSON response — none of this orchestration
        belongs in a request handler.
        """
        # ── Persist locally ─────────────────────────────────────────────
        try:
            dataset = self.create_from_form(form=form, current_user=current_user)
            logger.info("Created dataset: %s", dataset)
            self.move_feature_models(dataset)
        except Exception as exc:
            logger.exception("Exception while creating dataset locally: %s", exc)
            return {"status": "error", "code": 400, "message": str(exc)}

        def upload_files(zenodo, deposition_id):
            for feature_model in dataset.feature_models:
                zenodo.upload_file(dataset, deposition_id, feature_model)

        sync_error = self.publish_dataset(dataset, upload_files)
        if sync_error:
            return {"status": "partial", "code": 200, "message": sync_error}

        temp_path = current_user.temp_folder()
        if os.path.isdir(temp_path):
            shutil.rmtree(temp_path)

        return {"status": "ok", "code": 200, "message": "Everything works!"}
