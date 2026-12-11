from splent_framework.resources.generic_resource import GenericResource
from splent_framework.serialisers.serializer import Serializer

from app.features.dataset.models import BaseDataSet

file_fields = {"file_id": "id", "file_name": "name", "size": "get_formatted_size"}
file_serializer = Serializer(file_fields)

dataset_fields = {
    "dataset_id": "id",
    "created": "created_at",
    "name": "name",
    "doi": "get_uvlhub_doi",
    "files": "files",
    "downloads": "get_download_count",
    "views": "get_view_count",
}

dataset_serializer = Serializer(dataset_fields, related_serializers={"files": file_serializer})


class DataSetResource(GenericResource):
    def __init__(self):
        super().__init__(BaseDataSet, dataset_serializer)
        self.model_name = "DataSet"


def init_blueprint_api(api):
    """Function to register resources with the provided Flask-RESTful Api instance."""
    api.add_resource(DataSetResource, "/api/v1/datasets/", endpoint="datasets")
    api.add_resource(DataSetResource, "/api/v1/datasets/<int:id>", endpoint="dataset")
