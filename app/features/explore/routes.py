from flask import jsonify, render_template, request

from app.features.dataset.models import BaseDataSet
from app.features.explore import explore_bp
from app.features.explore.forms import ExploreForm
from app.features.explore.services import ExploreService

explore_service = ExploreService()


@explore_bp.route("/explore", methods=["GET"])
def index():
    filters = {
        "query": request.args.get("query", ""),
        "dataset_type": request.args.get("dataset_type", "any"),
        "publication_type": request.args.get("publication_type", "any"),
        "sorting": request.args.get("sorting", "newest"),
        "tags": request.args.getlist("tags"),
        "author": request.args.get("author", ""),
        "date_from": request.args.get("date_from", ""),
        "date_to": request.args.get("date_to", ""),
        "min_models": request.args.get("min_models", ""),
        "max_models": request.args.get("max_models", ""),
    }
    return render_template(
        "explore/index.html",
        form=ExploreForm(),
        filters=filters,
        dataset_types={key: model.type_label for key, model in BaseDataSet.dataset_types().items()},
    )


@explore_bp.route("/explore", methods=["POST"])
def search():
    try:
        datasets = explore_service.filter(**(request.get_json(silent=True) or {}))
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify([dataset.to_dict() for dataset in datasets])
